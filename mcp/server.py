#!/usr/bin/env python3
"""MCP server that slices models for the MakerBot Replicator (5th Generation). It never contacts the printer. See docs/mcp-server.md."""

import sys
import zipfile
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

sys.dont_write_bytecode = True  # keep __pycache__ out of the repository
sys.path.insert(0, str(Path(__file__).resolve().parent))
import slicing

Model = Annotated[str, Field(description="Absolute path of the STL model, in mm")]
X = Annotated[float, Field(ge=-126, le=126, description="Centre of the model, mm from the plate's centre (expected: right is positive)")]
Y = Annotated[float, Field(ge=-99.5, le=99.5, description="Centre of the model, mm from the plate's centre (expected: back is positive)")]
LayerHeight = Annotated[float, Field(ge=0.1, le=0.3, description="Layer height in mm")]
Raft = Annotated[bool, Field(description="Print on a raft")]

server = MCPServer(
    "makerbot",
    instructions="Slices STL models into .makerbot files for a MakerBot Replicator (5th Generation) and checks them. It only writes "
                 "files; it can't reach the printer. Tell the user about every finding before they print. No findings does not prove "
                 "that a model will print well. could_not_check means the model was not checked at those heights: say so. "
                 "Tell the user what sliced_on says: which computer sliced the model, and why if it was not this one.",
    log_level="WARNING",
)


def answer(function, *args):
    try:
        return function(*args)
    except (slicing.ToolProblem, slicing.tool.SliceError) as error:
        raise ToolError(str(error))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        raise ToolError(f"{type(error).__name__}: {error}")


@server.tool()
def slice_model(
    model: Model,
    output: Annotated[str, Field(description="Absolute path of the file to write, ending in .makerbot")],
    x: X = 0.0,
    y: Y = 0.0,
    layer_height: LayerHeight = 0.2,
    infill: Annotated[float, Field(ge=0, le=100, description="Infill in percent")] = 10.0,
    supports: Annotated[bool, Field(description="Print supports under overhangs")] = False,
    support_angle: Annotated[float | None, Field(ge=10, le=80, description="Only with supports: support surfaces that lean out more than "
                                                 "this many degrees from vertical. Lower means more support. Default 68")] = None,
    support_bridges: Annotated[bool, Field(description="Only with supports: also support spans held up at both ends")] = False,
    raft: Raft = True,
    slow_fill: Annotated[bool, Field(description="Print the fill and the inner outlines at 30 mm/s instead of 90. May help against slits "
                                                 "in top surfaces, not proven yet")] = False,
    overwrite: Annotated[bool, Field(description="Replace the output file if it exists")] = False,
) -> dict:
    """Slice an STL model into a .makerbot file. Returns the report on the file and the areas that may not print properly.

    The model keeps its orientation and stands on the plate. A print that does not fit on the plate is refused.
    """
    return answer(slicing.slice_model, model, output, x, y, layer_height, infill, supports, support_angle, support_bridges,
                  raft, slow_fill, overwrite)


@server.tool()
def report(file: Annotated[str, Field(description="Absolute path of a .makerbot file")]) -> dict:
    """Report on a sliced .makerbot file: print time, filament, size, position, layers and the settings used."""
    return answer(slicing.report, Path(file).expanduser())


@server.tool()
def check_model(model: Model, x: X = 0.0, y: Y = 0.0, layer_height: LayerHeight = 0.2, raft: Raft = True) -> dict:
    """Check an STL model, without slicing it, for areas that may not print properly without supports.

    Looks for: outside the build volume, small first-layer contact, steep overhangs, unsupported islands, and walls thinner than
    the nozzle. Each finding gives its position on the plate and its height above the bottom of the model.
    """
    return answer(slicing.check_model, model, x, y, layer_height, raft)


if __name__ == "__main__":
    server.run()
