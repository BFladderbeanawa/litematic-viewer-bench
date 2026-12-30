#pragma once

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <stdexcept>
#include <fstream>
#include <iomanip>
#include <utility>
#include <vector>
#ifdef TUFF_PROFILE
#include "draw_probe.hpp"
#endif

#ifndef DWMWA_BORDER_COLOR
#define DWMWA_BORDER_COLOR 34
#endif
#ifndef DWMWA_COLOR_DEFAULT
#define DWMWA_COLOR_DEFAULT 0xFFFFFFFFu
#endif

// Only called on the GUI thread. Buffer timestamps in memory until the last
// successful scene Present; never time an idle UI frame or write during orbit.
struct BenchProbe {
  using Clock = std::chrono::steady_clock;
  using Time = Clock::time_point;
  struct Frame {
    double interval, redraw, gpu;
#ifdef TUFF_PROFILE
    double beforeDraw, draw, upload, ui, present;
    std::vector<DrawProbe::Span> wallSpans, gpuSpans;
    uint32_t bvhInstances;
#endif
  };
#ifdef TUFF_PROFILE
  Time drawStart, uploadStart, uploadEnd, presentStart;
#endif
  std::filesystem::path output;
  std::vector<Frame> frames;
  Time opened, ready, previous;
  double firstMs = 0;
  int intervals = 0;
  bool drew = false;

  static double ms(Time end, Time begin) {
    return std::chrono::duration<double, std::milli>(end - begin).count();
  }

  void start(auto& app, const std::filesystem::path& path) {
    const auto* file = _wgetenv(L"TUFF_BENCH_FILE");
    const auto* count = std::getenv("TUFF_BENCH_FRAMES");
    if (!file || !*file || !count || path.empty() || app.cpu || app.input.minimal)
      throw std::runtime_error("Expected benchmark output, frame count and GPU viewer input");
    char* end = nullptr;
    const long n = std::strtol(count, &end, 10);
    if (*end || n < 2 || n > 10001) throw std::runtime_error("Invalid frame count");
    intervals = int(n - 1);
    frames.reserve(intervals);
    output = file;
    app.vsync = false;
    app.quality.motionPercent = 100;
    app.quality.motionAA = false;
    const int chrome = int(std::round(52 * app.scale) + std::round(34 * app.scale));
    RECT rect{0, 0, 1920, 1080 + chrome};
    const HWND window = app.input.window;
    if (!AdjustWindowRectExForDpi(&rect, GetWindowLongW(window, GWL_STYLE), FALSE,
                                  GetWindowLongW(window, GWL_EXSTYLE), GetDpiForWindow(window)) ||
        !SetWindowPos(window, nullptr, 0, 0, rect.right - rect.left, rect.bottom - rect.top,
                      SWP_NOZORDER | SWP_NOACTIVATE)) throw std::runtime_error("Cannot size test window");
    opened = Clock::now();
  }

  void loaded() {
    if (ready != Time{}) throw std::runtime_error("Scene changed during benchmark");
    ready = Clock::now();
  }

  bool presented(const auto& app) {
    const auto now = Clock::now();
    const auto& scene = *app.scene;
    const auto& cfg = scene.cfg;
    if (cfg.width != 1920 || cfg.height != 1080 || cfg.ssaa != 1 || cfg.historySamples ||
        cfg.rayTracing || scene.onCpu() || !cfg.showEntities || !cfg.showSigns || app.vsync ||
        scene.fallback || !scene.info.nonAirBlocks || app.settingsOpen || app.debugOpen)
      throw std::runtime_error("Unexpected benchmark scene or rendering mode");
    if (!firstMs) {
      // The initial fitted view is not a motion sample. Timestamp it against
      // process creation just once; all intervals use the monotonic clock.
      FILETIME created, exited, kernel, user, current;
      if (!GetProcessTimes(GetCurrentProcess(), &created, &exited, &kernel, &user))
        throw std::runtime_error("Cannot time process launch");
      GetSystemTimePreciseAsFileTime(&current);
      auto ticks = [](FILETIME t) { return (uint64_t(t.dwHighDateTime) << 32) | t.dwLowDateTime; };
      firstMs = double(ticks(current) - ticks(created)) / 10000.;
      return false;
    }
    if (!app.refine) throw std::runtime_error("Expected a moving camera");
    if (previous != Time{}) {
      frames.push_back({ms(now, previous), app.stats.renderMs, scene.gpuMs,
#ifdef TUFF_PROFILE
                        ms(drawStart, previous), ms(uploadStart, drawStart), ms(uploadEnd, uploadStart),
                        ms(presentStart, uploadEnd), ms(now, presentStart),
                        std::move(drawProbe.wall), std::move(drawProbe.gpu), scene.stats.entityBvhInstances,
#endif
      });
    }
    previous = now;
    if (frames.size() != size_t(intervals)) return false;

    std::ofstream out;
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.open(output, std::ios::binary);
    out << std::setprecision(12) << "{\"read_ms\":" << scene.info.loadMs
        << ",\"pack_ms\":" << scene.info.packMs << ",\"upload_ms\":" << scene.stats.uploadMs
        << ",\"open_to_ready_ms\":" << ms(ready, opened) << ",\"first_frame_ms\":" << firstMs
        << ",\"viewport\":\"" << cfg.width << 'x' << cfg.height << "\",\"motion_spp\":" << cfg.ssaa * cfg.ssaa
        << ",\"entity_count\":" << scene.entityCount << ",\"sign_count\":" << scene.signCount
        << ",\"entity_bvh\":" << std::boolalpha << (app.entityBvh && !scene.entityRasterFallback)
        << ",\"frames\":[";
    for (const auto& f : frames) {
      if (&f != frames.data()) out << ',';
      out << '[' << f.interval << ',' << f.redraw << ',' << f.gpu << ']';
    }
#ifdef TUFF_PROFILE
    out << "],\"phases_ms\":[";
    for (const auto& f : frames) {
      if (&f != frames.data()) out << ',';
      out << '[' << f.beforeDraw << ',' << f.draw << ',' << f.upload << ',' << f.ui << ',' << f.present << ']';
    }
    auto spans = [&](const auto& values) {
      out << '[';
      for (const auto& span : values) {
        if (&span != values.data()) out << ',';
        out << "[\"" << span.name << "\"," << span.ms << ']';
      }
      out << ']';
    };
    out << "],\"draw_details\":[";
    for (const auto& f : frames) {
      if (&f != frames.data()) out << ',';
      out << "{\"bvh_instances\":" << f.bvhInstances << ",\"wall_ms\":";
      spans(f.wallSpans);
      out << ",\"gpu_ms\":";
      spans(f.gpuSpans);
      out << '}';
    }
#endif
    out << "]}";
    out.close();
    return true;
  }
};
