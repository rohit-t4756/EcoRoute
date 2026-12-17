# Third-party code (vendored)

| Library | Version | Use | Source | Licence | sha256 |
|---|---|---|---|---|---|
| RoutingKit | git submodule, revision 54d49bb | CCH (customizable contraction hierarchies), nested-dissection order | https://github.com/RoutingKit/RoutingKit | BSD-2-Clause (`RoutingKit/LICENSE`) | (submodule) |
| doctest | 2.4.12 | Unit tests (`tests/`) | https://raw.githubusercontent.com/doctest/doctest/v2.4.12/doctest/doctest.h | MIT (`doctest/LICENSE.txt`) | `doctest.h` 94029a7d32da24a56249658147dbd2b33ff0b9ed665295cbbaf19aafff5b0ced |
| nlohmann/json | 3.12.0 | JSON: snapshot manifests, config, the `--serve` protocol | https://github.com/nlohmann/json/releases/download/v3.12.0/json.hpp | MIT (`nlohmann/LICENSE.MIT`) | `json.hpp` aaf127c04cb31c406e5b04a63f1ae89369fccde6d8fa7cdda1ed4f32dfc5de63 |

Only the RoutingKit sources the CCH needs are compiled (see `../CMakeLists.txt`); its OSM reader is not used.
