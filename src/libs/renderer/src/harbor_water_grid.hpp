#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <span>

namespace windsbay::graphics
{
struct WaterVertex
{
    float x, y, z;
    uint32_t color;
};

inline constexpr int waterColumns = 25;
inline constexpr int waterRows = 31;
inline constexpr int surfaceColumns = 49;
inline constexpr int surfaceRows = 61;

template <int Rows, int Columns>
constexpr auto MakeWaterIndices()
{
    static_assert(Rows * Columns <= 65536 && Rows > 1 && Columns > 1);
    std::array<uint16_t, (Rows - 1) * (Columns - 1) * 6> indices{};
    auto out = indices.begin();
    for (int row = 0; row < Rows - 1; ++row)
        for (int col = 0; col < Columns - 1; ++col)
        {
            const auto top = row * Columns + col;
            const auto bottom = top + Columns;
            *out++ = top;
            *out++ = top + 1;
            *out++ = bottom;
            *out++ = bottom;
            *out++ = top + 1;
            *out++ = bottom + 1;
        }
    return indices;
}

inline std::span<const uint16_t> WaterGridIndices(bool synchronized)
{
    // Both paths share the diagonal used by SampleHarborSurface.
    static const auto coarse = MakeWaterIndices<waterRows, waterColumns>();
    static const auto fine = MakeWaterIndices<surfaceRows, surfaceColumns>();
    if (synchronized)
        return fine;
    return coarse;
}
}
