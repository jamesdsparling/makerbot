"""The USB cable: the printer's bulk endpoints, through pyusb. See docs/sending.md."""

import errno

from printer import Disconnected, PrinterError

VENDOR, PRODUCT = 0x23C1, 5
PRINTER_CLASS = 7
READ_SIZE = 16384  # a multiple of the packet size, or a long packet would be an error
READ_TIMEOUT = 300  # ms; also how long the line must be quiet before a connection starts
WRITE_SIZE = 8192  # as MakerBot Desktop did
WRITE_TIMEOUT = 10000  # ms


class UsbTransport:
    def __init__(self):
        """Open the printer. It is only looked up by its USB ids; the first bytes are sent by write()."""
        try:
            import usb.core
            import usb.util
        except ImportError:
            raise PrinterError("pyusb is not installed: start this with tools/send/send, see docs/sending.md")
        self._usb = usb
        try:
            devices = list(usb.core.find(find_all=True, idVendor=VENDOR, idProduct=PRODUCT))
        except usb.core.NoBackendError:
            raise PrinterError("libusb is not installed: start this with tools/send/send, see docs/sending.md")
        if not devices:
            raise PrinterError("no printer found on USB: is it switched on and the cable connected?")
        if len(devices) > 1:
            raise PrinterError("more than one printer found on USB: connect only one")
        self._device = devices[0]
        try:
            self._claim()
        except usb.core.USBError as error:
            self.close()
            raise PrinterError(f"can't open the printer on USB: {error}. Is another program using it?")
        except BaseException:
            self.close()
            raise

    def _claim(self):
        usb = self._usb
        try:
            configuration = self._device.get_active_configuration()
        except usb.core.USBError:
            self._device.set_configuration()
            configuration = self._device.get_active_configuration()
        interface = usb.util.find_descriptor(configuration, bInterfaceClass=PRINTER_CLASS)
        if interface is None:
            raise PrinterError("the USB device has no printer interface")
        bulk = [endpoint for endpoint in interface
                if usb.util.endpoint_type(endpoint.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK]
        incoming = [e for e in bulk if usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN]
        outgoing = [e for e in bulk if usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT]
        if not incoming or not outgoing:
            raise PrinterError("the USB device has no pair of bulk endpoints")
        self._in, self._out = incoming[0], outgoing[0]
        usb.util.claim_interface(self._device, interface)

    def read(self):
        try:
            return bytes(self._in.read(READ_SIZE, timeout=READ_TIMEOUT))
        except self._usb.core.USBError as error:
            if error.errno == errno.ETIMEDOUT:
                return b""
            raise Disconnected(f"lost the connection to the printer: {error}")

    def write(self, data):
        sent = 0
        while sent < len(data):
            chunk = data[sent : sent + WRITE_SIZE]
            # A last chunk of only full packets gives the printer no sign that it is the end, so hold back one byte and send it
            # on its own. A last chunk of WRITE_SIZE goes out as it is, as Desktop sent it: see docs/sending.md.
            if len(chunk) < WRITE_SIZE and len(chunk) % self._out.wMaxPacketSize == 0:
                chunk = chunk[:-1]
            try:
                count = self._out.write(chunk, timeout=WRITE_TIMEOUT)
            except self._usb.core.USBError as error:
                raise Disconnected(f"lost the connection to the printer: {error}")
            if count < 1:
                raise Disconnected("lost the connection to the printer: it takes no more data")
            sent += count

    def close(self):
        self._usb.util.dispose_resources(self._device)
