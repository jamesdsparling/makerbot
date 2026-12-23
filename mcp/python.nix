# Python with the libraries the MCP server needs, at fixed versions. See docs/mcp.md.
let
  nixpkgs = fetchTarball "https://github.com/NixOS/nixpkgs/archive/1e69be93f90631933f1b6cb823bc985c152d2575.tar.gz";
in
(import nixpkgs { }).python3.withPackages (packages: [ packages.mcp packages.numpy packages.shapely ])
