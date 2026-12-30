#pragma once

#include <chrono>
#include <vector>

// Only active during Projection::draw on the viewer thread, never during upload.
struct DrawProbe {
  using Clock = std::chrono::steady_clock;
  struct Span { const char* name; double ms; };
  std::vector<Span> wall, gpu;
  Clock::time_point previous;
  const char* phase = nullptr;

  void begin(Clock::time_point start) {
    wall.clear();
    gpu.clear();
    previous = start;
    phase = "Draw setup";
  }

  void mark(const char* next, Clock::time_point now = Clock::now()) {
    if (!phase) return;
    wall.push_back({phase, std::chrono::duration<double, std::milli>(now - previous).count()});
    previous = now;
    phase = next;
  }
};

extern thread_local DrawProbe drawProbe;
