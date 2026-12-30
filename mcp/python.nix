# Python with the libraries the MCP server needs, at fixed versions. See docs/mcp-server.md.
let
  nixpkgs = fetchTarball {
    url = "https://github.com/NixOS/nixpkgs/archive/1e69be93f90631933f1b6cb823bc985c152d2575.tar.gz";
    sha256 = "1l2gfhv0j1fcfld8yclkp2qcq177v03li37rljv1gww4gyz4zk0w";
  };
in
(import nixpkgs { }).python3.withPackages (packages: [ packages.mcp packages.numpy packages.shapely ])
