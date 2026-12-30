#include "viewer_export.hpp"

#include <chrono>
#include <iostream>
#include <filesystem>

// The standalone renderer omits entity and sign details. Use the same projection,
// camera fit and PNG writer as the viewer, without creating a preview window.
int wmain(int argc, wchar_t** argv) try {
    if (argc != 4) {
        std::cerr << "Usage: tuff_png INPUT.litematic MATERIALS.zip OUTPUT.png\n";
        return 2;
    }
    dda::RenderOptions options;
    options.schematicPath = argv[1];
    options.clientJarPath = argv[2];
    options.shaderDir = std::filesystem::absolute(argv[0]).parent_path() / "shaders";
    const std::filesystem::path output(argv[3]);
    if (std::filesystem::exists(output)) throw std::runtime_error("Output already exists");

    viewer::Projection scene(options);
    if (scene.fallback || scene.stats.gpuName.empty())
        throw std::runtime_error("Missing material pack or Vulkan device");
    viewer::Quality quality;
    quality.background = viewer::Quality::Transparent;
    viewer::Camera camera;
    const viewer::ExportOptions png{1920, 1080, 0};
    scene.fitVisible(camera, double(png.width) / png.height, quality);
    viewer::ExportProgress progress;
    const auto start = std::chrono::steady_clock::now();
    if (!viewer::exportPng(scene, camera, quality, png, output, progress))
        throw std::runtime_error("Export cancelled");
    const auto elapsed = std::chrono::steady_clock::now() - start;
    std::cout << "Vulkan\t" << scene.stats.gpuName << '\t' << scene.entityCount << '\t'
              << scene.signCount << '\t' << std::chrono::duration<double, std::milli>(elapsed).count() << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
