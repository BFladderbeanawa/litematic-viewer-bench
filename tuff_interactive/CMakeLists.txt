cmake_minimum_required(VERSION 3.24)
project(tuff_interactive LANGUAGES CXX C)
set(TUFF_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/../tuffviewer-src-3f57ed1" CACHE PATH "TuffViewer v0.1.4 checkout")
set(TUFF_WITH_OIDN OFF CACHE BOOL "No denoiser for interactive DDA")
set(DDA_BUILD_VIEWER ON CACHE BOOL "Use the upstream Windows viewer")
add_subdirectory("${TUFF_SOURCE}" tuff EXCLUDE_FROM_ALL)

# Instrument generated copies only in this build tree. Keep upstream
# resources, compiler flags, shaders, linked libraries and presentation path.
set(source "${TUFF_SOURCE}/src/viewer.cpp")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${source}")
file(READ "${source}" viewer)
function(inject anchor replacement)
  string(FIND "${viewer}" "${anchor}" first)
  string(FIND "${viewer}" "${anchor}" last REVERSE)
  if(first EQUAL -1 OR NOT first EQUAL last)
    message(FATAL_ERROR "Expected one v0.1.4 hook in ${source}: ${anchor}")
  endif()
  string(REPLACE "${anchor}" "${replacement}" modified "${viewer}")
  set(viewer "${modified}" PARENT_SCOPE)
endfunction()

inject("namespace viewer {" "#include \"bench_probe.hpp\"\nnamespace viewer {")
inject("struct Viewer : ProjectionSession {" "struct Viewer : ProjectionSession {\n  BenchProbe probe;")
inject("  app.open(path);" [=[  app.probe.start(app, path);
  app.open(path);]=])
inject("        finishLoad();" "        finishLoad();\n        probe.loaded();")
# Replace keyboard/mouse navigation only. Fit, draw, upload and Present stay native.
string(FIND "${viewer}" "    const bool controls = !popup && input.focused" begin)
string(FIND "${viewer}" "    const bool unchanged = !fit && !moving" end)
if(begin LESS 0 OR end LESS_EQUAL begin)
  message(FATAL_ERROR "Missing v0.1.4 navigation block")
endif()
math(EXPR length "${end} - ${begin}")
string(SUBSTRING "${viewer}" ${begin} ${length} navigation)
inject("${navigation}" [=[    const bool fit = std::exchange(frameRequested, false);
    const bool moving = !fit;
    if (moving) camera.orbit(2.0 * h / probe.intervals, 0, h);
]=])
inject("      scene->previewUploaded=true;" "      scene->previewUploaded=true;\n      probe.drew = true;")
inject("    app.ui();" [=[    app.probe.drew = false;
    app.ui();
    if (!app.error.empty() || app.paused || app.restoring) return 2;]=])
inject("      app.afterPresent();" [=[      if (app.probe.drew && app.probe.presented(app)) return 0;
      app.afterPresent();]=])
inject("    if (!input.focused && !app.pending.valid())\n      MsgWaitForMultipleObjectsEx(0,nullptr,100,QS_ALLINPUT,MWMO_INPUTAVAILABLE);"
       "    else return 3; // Never bridge a failed Present with a timing sample.")
inject("ShowWindow(window,show);" "ShowWindow(window,SW_SHOWNOACTIVATE);")
inject("MessageBoxA(nullptr,e.what(),\"Tuff Viewer\",MB_ICONERROR);" "std::fprintf(stderr, \"%s\\n\", e.what());")
option(TUFF_PROFILE "Record main-thread phase boundaries for VS Code" OFF)
if(TUFF_PROFILE)
  target_compile_definitions(tuff_viewer PRIVATE TUFF_PROFILE)
  inject("#include \"bench_probe.hpp\"" "#include \"bench_probe.hpp\"\nthread_local DrawProbe drawProbe;")
  # Enable the existing third timestamp for readback, not shader counters.
  inject("    options.rasterDisplays = !entityBvh;" "    options.timings = true;\n    options.rasterDisplays = !entityBvh;")
  inject("      auto* pixels = scene->draw(" "      probe.drawStart = start;\n      drawProbe.begin(start);\n      auto* pixels = scene->draw(")
  inject("      display.upload(pixels," "      probe.uploadStart = BenchProbe::Clock::now();\n      drawProbe.mark(nullptr, probe.uploadStart);\n      display.upload(pixels,")
  inject("      scene->previewUploaded=true;" "      probe.uploadEnd = BenchProbe::Clock::now();\n      scene->previewUploaded=true;")
  inject("    if (display.present(shown && app.vsync)) {" "    app.probe.presentStart = BenchProbe::Clock::now();\n    if (display.present(shown && app.vsync)) {")

  function(profile_renderer unit)
    set(source "${TUFF_SOURCE}/src/${unit}.cpp")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${source}")
    file(READ "${source}" viewer)
    if(unit STREQUAL "headless_snapshot")
      inject("    res = vkQueueSubmit(queue, 1, &si, fence);" [=[    drawProbe.mark("vkQueueSubmit");
    res = vkQueueSubmit(queue, 1, &si, fence);
    drawProbe.mark("vkWaitForFences");]=])
      inject("    } while (res == VK_TIMEOUT);" [=[    } while (res == VK_TIMEOUT);
    drawProbe.mark("Timestamp queries and bookkeeping");]=])
      inject("      lastSubmitMs = ms;" [=[      if (drawProbe.phase && ctx.stageTimestamps) {
        drawProbe.gpu.push_back({graphics ? "Entity graphics" : "DDA", double((ts[1]-ts[0]) & ctx.timestampMask)*scale});
        if (readback) drawProbe.gpu.push_back({"Pixel readback", double((ts[2]-ts[1]) & ctx.timestampMask)*scale});
      }
      lastSubmitMs = ms;]=])
      inject("    auto rasterize = [&](bool seeded) -> bool {" [=[    auto rasterize = [&](bool seeded) -> bool {
      drawProbe.mark("Entity command recording");]=])
      inject("        if (!finishWork(\"Entity draw\",true) || !beginWork()) return false;" [=[        if (!finishWork("Entity draw",true) || !beginWork()) return false;
        drawProbe.mark("Entity command recording");]=])
      inject("    for (uint32_t row = 0; row < cfg.height;) {" [=[    for (uint32_t row = 0; row < cfg.height;) {
      drawProbe.mark("DDA command recording");]=])
      inject("      if (!rasterize(true)) return false;" [=[      if (!rasterize(true)) return false;
      drawProbe.mark("Readback command recording");]=])
      inject("    } else {\n      if (ctx.stageTimestamps) vkCmdWriteTimestamp" [=[    } else {
      drawProbe.mark("Readback command recording");
      if (ctx.stageTimestamps) vkCmdWriteTimestamp]=])
      inject("    vmaInvalidateAllocation(ctx.allocator, ctx.frame->readbackBuffer.allocation, 0, frameBytes);" [=[    drawProbe.mark("Host readback and RGBA conversion");
    vmaInvalidateAllocation(ctx.allocator, ctx.frame->readbackBuffer.allocation, 0, frameBytes);]=])
    else()
      inject("    if (!gpu.draw(layer,view,metrics,error,pixels)) return false;" [=[    if (!gpu.draw(layer,view,metrics,error,pixels)) return false;
    drawProbe.mark("Capture and draw cleanup");]=])
      inject("    vkc::composeBackground(frame,view,*pixels,rgba.data());" [=[    drawProbe.mark("CPU background composition");
    vkc::composeBackground(frame,view,*pixels,rgba.data());
    drawProbe.mark("Capture and draw cleanup");]=])
    endif()
    set(output "${CMAKE_CURRENT_BINARY_DIR}/instrumented_${unit}.cpp")
    file(CONFIGURE OUTPUT "${output}" CONTENT "#include \"${CMAKE_CURRENT_SOURCE_DIR}/draw_probe.hpp\"\n${viewer}" @ONLY)
    get_target_property(sources dda_renderer_lib SOURCES)
    list(TRANSFORM sources REPLACE "^src/${unit}[.]cpp$" "${output}")
    set_property(TARGET dda_renderer_lib PROPERTY SOURCES "${sources}")
  endfunction()
  profile_renderer(headless_snapshot)
  profile_renderer(tuff_render)
endif()
file(CONFIGURE OUTPUT instrumented_viewer.cpp CONTENT "${viewer}" @ONLY)
get_target_property(sources tuff_viewer SOURCES)
list(TRANSFORM sources REPLACE "^src/viewer[.]cpp$" "${CMAKE_CURRENT_BINARY_DIR}/instrumented_viewer.cpp")
set_property(TARGET tuff_viewer PROPERTY SOURCES "${sources}")
set_target_properties(tuff_viewer PROPERTIES OUTPUT_NAME tuff_interactive)
target_include_directories(tuff_viewer PRIVATE "${TUFF_SOURCE}/src" "${CMAKE_CURRENT_SOURCE_DIR}")
