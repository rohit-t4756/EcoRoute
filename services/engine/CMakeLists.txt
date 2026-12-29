cmake_minimum_required(VERSION 3.24)
project(EcoRouteEngine VERSION 0.3.0 LANGUAGES CXX)

# EcoRoute routing engine (docs/redesign/plan.md, Phase 8): turn-expanded CCH on RoutingKit,
# route spectrum, constraint mode, uncertainty-aware eco labels, one-shot and --serve CLI.

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
include(CTest)

set(ECOROUTE_SANITIZERS "" CACHE STRING "Sanitizers for GCC/Clang, e.g. address,undefined")

set(RK "${CMAKE_CURRENT_SOURCE_DIR}/third_party/RoutingKit")
if(NOT EXISTS "${RK}/include/routingkit/customizable_contraction_hierarchy.h")
  message(FATAL_ERROR "RoutingKit missing: git submodule update --init services/engine/third_party/RoutingKit")
endif()
find_package(OpenMP REQUIRED COMPONENTS CXX)
find_package(Threads REQUIRED)

# Only the RoutingKit sources the CCH needs (no OSM/protobuf/zlib). Portable flags: no -march=native,
# no -ffast-math.
set(RK_SOURCES bit_select bit_vector contraction_hierarchy customizable_contraction_hierarchy graph_util
               id_mapper nested_dissection timer vector_io)
list(TRANSFORM RK_SOURCES PREPEND "${RK}/src/")
list(TRANSFORM RK_SOURCES APPEND ".cpp")
add_library(ecoroute_routingkit STATIC ${RK_SOURCES})
target_include_directories(ecoroute_routingkit SYSTEM PUBLIC "${RK}/include")
target_compile_options(ecoroute_routingkit PRIVATE -O3 -w)
target_compile_definitions(ecoroute_routingkit PRIVATE NDEBUG)
target_link_libraries(ecoroute_routingkit PUBLIC OpenMP::OpenMP_CXX Threads::Threads)
set_target_properties(ecoroute_routingkit PROPERTIES POSITION_INDEPENDENT_CODE ON)

add_library(ecoroute_engine STATIC
  src/common/sha256.cpp src/common/columns.cpp
  src/graph/graph.cpp
  src/snapshot/energy.cpp
  src/turns/turn_graph.cpp
  src/metric/metric.cpp
  src/objective/objective.cpp
  src/search/cch_index.cpp src/search/dijkstra.cpp
  src/route/snap.cpp src/route/evaluate.cpp src/route/uncertainty.cpp src/route/spectrum.cpp
  src/engine/config.cpp src/engine/dataset.cpp src/engine/engine.cpp)
target_include_directories(ecoroute_engine PUBLIC src)
target_include_directories(ecoroute_engine SYSTEM PUBLIC third_party)
target_link_libraries(ecoroute_engine PUBLIC ecoroute_routingkit)
target_compile_options(ecoroute_engine PRIVATE -Wall -Wextra -Wpedantic)

add_executable(ecoroute_route apps/ecoroute_route.cpp)
target_link_libraries(ecoroute_route PRIVATE ecoroute_engine)
target_compile_options(ecoroute_route PRIVATE -Wall -Wextra -Wpedantic)

if(ECOROUTE_SANITIZERS)
  foreach(t ecoroute_engine ecoroute_route)
    target_compile_options(${t} PRIVATE -fsanitize=${ECOROUTE_SANITIZERS} -fno-omit-frame-pointer)
    target_link_options(${t} PRIVATE -fsanitize=${ECOROUTE_SANITIZERS})
  endforeach()
endif()

if(BUILD_TESTING)
  file(GLOB TEST_SOURCES CONFIGURE_DEPENDS tests/test_*.cpp)
  add_executable(ecoroute_tests tests/main.cpp ${TEST_SOURCES})
  target_link_libraries(ecoroute_tests PRIVATE ecoroute_engine)
  target_include_directories(ecoroute_tests PRIVATE tests)
  if(ECOROUTE_SANITIZERS)
    target_compile_options(ecoroute_tests PRIVATE -fsanitize=${ECOROUTE_SANITIZERS} -fno-omit-frame-pointer)
    target_link_options(ecoroute_tests PRIVATE -fsanitize=${ECOROUTE_SANITIZERS})
  endif()
  add_test(NAME ecoroute_tests COMMAND ecoroute_tests)
  set_tests_properties(ecoroute_tests PROPERTIES ENVIRONMENT "ECOROUTE_ROUTE_BIN=$<TARGET_FILE:ecoroute_route>")
endif()
