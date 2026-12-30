cmake_minimum_required(VERSION 3.24)
project(tuff_png LANGUAGES CXX C)

set(TUFF_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/../tuffviewer-src-9a5d43c" CACHE PATH "TuffViewer source tree")
set(TUFF_WITH_OIDN OFF CACHE BOOL "Disable neural path tracing denoiser")
set(DDA_BUILD_VIEWER OFF CACHE BOOL "Build renderer library without GUI")
add_subdirectory("${TUFF_SOURCE}" tuff EXCLUDE_FROM_ALL)

# The viewer hardcodes a perspective Camera parameter. Accept a camera with the
# same view(bounds) interface; leave the upstream export body and shaders intact.
set(export_header "${TUFF_SOURCE}/src/viewer_export.hpp")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${export_header}")
file(READ "${export_header}" original)
string(REPLACE "const Camera& camera" "const auto& camera" adapted "${original}")
if(adapted STREQUAL original)
  message(FATAL_ERROR "Unexpected TuffViewer export signature; use revision 9a5d43c")
endif()
file(CONFIGURE OUTPUT benchmark_export.hpp CONTENT "${adapted}" @ONLY)

# Projection discards the CPU scene after upload. Retain only its two texture
# counters so the exporter can reject a partially procedural atlas, too.
set(scene_header "${TUFF_SOURCE}/src/viewer_scene.hpp")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${scene_header}")
file(READ "${scene_header}" original)
string(REPLACE "bool fallback = false;" "uint32_t loadedFromJar = 0, generatedFallback = 0;" adapted "${original}")
string(REPLACE "fallback = scene.assets.loadedFromJar == 0;"
               "loadedFromJar = scene.assets.loadedFromJar; generatedFallback = scene.assets.generatedFallback;"
               adapted "${adapted}")
file(CONFIGURE OUTPUT viewer_scene.hpp CONTENT "${adapted}" @ONLY)

add_executable(tuff_png main.cpp)
target_compile_features(tuff_png PRIVATE cxx_std_20)
target_include_directories(tuff_png PRIVATE "${CMAKE_CURRENT_BINARY_DIR}" "${TUFF_SOURCE}/src")
target_compile_definitions(tuff_png PRIVATE UNICODE _UNICODE NOMINMAX WIN32_LEAN_AND_MEAN)
target_link_libraries(tuff_png PRIVATE dda_renderer_lib shell32)
if(MINGW)
  target_compile_options(tuff_png PRIVATE -finput-charset=UTF-8 -fexec-charset=UTF-8)
  target_link_options(tuff_png PRIVATE -municode -static -static-libgcc -static-libstdc++)
endif()
# Use the very same shader directory produced by the upstream renderer target.
set_target_properties(tuff_png PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/tuff")
# The benchmark receives a verified vanilla client JAR at runtime; no fallback
# resource is copied beside the executable.
