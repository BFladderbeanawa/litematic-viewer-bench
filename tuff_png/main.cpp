#include <windows.h>
#include "tuff_render.hpp"
#include "atlas_probe.hpp"

#include <chrono>
#include <iostream>
#include <filesystem>
#include <algorithm>
#include <cmath>
#include <numbers>

namespace {
constexpr unsigned width = 3840, height = 2160, ssaa = 2;

// Match Blockscope 90a2142 Camera::new: yaw 45 from +Z, elevation 30,
// 16 output pixels of padding. Both renderers use the same half-open bounds.
struct OrthoCamera {
    double x0, y0, z0, x1, y1, z1;

    tuff::vkc::SnapshotView view() const {
        const double dx = x1-x0, dy = y1-y0, dz = z1-z0;
        if (!(dx > 0 && dy > 0 && dz > 0)) throw std::runtime_error("Invalid camera bounds");
        const double horizontal = (dx + dz) / std::sqrt(2.0);
        const double vertical = horizontal * 0.5 + dy * std::sqrt(0.75);
        const double scale = std::min((width - 32) / horizontal, (height - 32) / vertical);
        const double distance = std::hypot(dx, dy, dz);
        const double offset = distance * std::sqrt(0.375);
        tuff::vkc::SnapshotView result;
        result.orthographic = true;
        result.orthoHalfHeight = float(height / (2 * scale));
        // DDA yaw is measured from +X; -45 degrees matches Blockscope yaw 45.
        result.camera = {(x0+x1)*0.5 - offset, (y0+y1+distance)*0.5, (z0+z1)*0.5 + offset,
                         -std::numbers::pi_v<float>/4, -std::numbers::pi_v<float>/6};
        return result;
    }
};
}
int wmain(int argc, wchar_t** argv) try {
    if (argc != 10) {
        std::cerr << "Usage: tuff_png INPUT.litematic CLIENT.jar OUTPUT.png X0 Y0 Z0 X1 Y1 Z1\n";
        return 2;
    }
    dda::RenderOptions options;
    options.schematicPath = argv[1];
    options.clientJarPath = argv[2];
    options.shaderDir = std::filesystem::absolute(argv[0]).parent_path() / "shaders";
    const std::filesystem::path output(argv[3]);
    if (std::filesystem::exists(output)) throw std::runtime_error("Output already exists");

    // The harness verifies the entire JAR against its pinned SHA-256 before timing.
    // Standalone calls must also reject the viewer's bundled 4x4 archive.
    if (std::filesystem::file_size(options.clientJarPath) != 23028853)
        throw std::runtime_error("Expected the Minecraft Java 1.20.1 client JAR");
    options.timings = true;
    tuff::render::Renderer scene(options);
    if (scene.onCpu() || scene.stats.gpuName.empty()) throw std::runtime_error("Missing Vulkan device");
    tuff::render::Quality quality;
    quality.background = tuff::render::Quality::Transparent;
    tuff::vkc::HeadlessSnapshotConfig frame;
    quality.apply(frame);
    frame.width = width;
    frame.height = height;
    frame.ssaa = ssaa;
    const OrthoCamera camera{std::stod(argv[4]), std::stod(argv[5]), std::stod(argv[6]),
                             std::stod(argv[7]), std::stod(argv[8]), std::stod(argv[9])};
    tuff::render::ExportProgress progress;
    const auto start = std::chrono::steady_clock::now();
    if (!scene.exportPng(frame, camera.view(), 1, output, progress))
        throw std::runtime_error("Export cancelled");
    const auto elapsed = std::chrono::steady_clock::now() - start;
    const auto& t = scene.info.stages;
    std::cout << "Vulkan\t" << scene.stats.gpuName << '\t' << scene.entityCount << '\t'
              << scene.signCount << '\t' << std::chrono::duration<double, std::milli>(elapsed).count()
              << '\t' << frame.ssaa << '\t' << atlas.loaded << '\t' << atlas.generated
              << "\t{\"load\":" << scene.info.loadMs << ",\"pack\":" << scene.info.packMs
              << ",\"materials\":" << t.materialsMs << ",\"atlas\":" << t.atlasMs
              << ",\"details\":" << t.detailsMs << ",\"bounds\":" << t.boundsMs
              << ",\"device\":" << t.deviceMs << ",\"textures\":" << t.texturesMs
              << ",\"voxels\":" << t.voxelsMs << ",\"graphics\":" << t.graphicsMs
              << ",\"pipelines\":" << t.pipelinesMs << ",\"draw\":" << t.drawMs
              << ",\"gpu_compute\":" << t.gpuComputeMs << ",\"gpu_graphics\":" << t.gpuGraphicsMs
              << ",\"gpu_readback\":" << t.gpuReadbackMs << ",\"png_init\":" << t.pngInitMs
              << ",\"png_write\":" << t.pngWriteMs << ",\"png_finish\":" << t.pngFinishMs << "}\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
