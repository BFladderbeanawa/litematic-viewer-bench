#pragma once
#include <cstdint>
#include <stdexcept>

// A benchmark process prepares exactly one scene before emitting its report.
struct AtlasCounts {
    std::uint32_t loaded, generated;
};
inline AtlasCounts atlas{};

inline void inspectAtlas(const auto& assets) {
    atlas = {assets.loadedFromJar, assets.generatedFallback};
    if (!atlas.loaded || atlas.generated || assets.loadedFromDir)
        throw std::runtime_error("Expected only JAR textures; material fallback refused");
}
