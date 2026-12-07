#pragma once

#ifdef _WIN32
#include <d3d9.h>

#include <array>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <string_view>
#include <vector>

namespace storm
{
class GpuFrameTimer
{
  public:
    GpuFrameTimer(IDirect3DDevice9 &device, std::filesystem::path output, uint32_t warmupFrames, uint32_t sampleFrames);

    void Begin();
    void End();
    void Finish(std::string_view status);

  private:
    struct QueryRelease
    {
        void operator()(IDirect3DQuery9 *query) const { query->Release(); }
    };
    using QueryPtr = std::unique_ptr<IDirect3DQuery9, QueryRelease>;
    using Clock = std::chrono::steady_clock;

    struct Slot
    {
        QueryPtr begin, end, frequency, disjoint;
        Clock::time_point cpuStart;
        double cpuMs = 0.0;
        uint32_t frame = 0;
    };

    struct Sample
    {
        uint32_t frame;
        double cpuMs;
        double gpuMs;
    };

    static QueryPtr MakeQuery(IDirect3DDevice9 &device, D3DQUERYTYPE type);
    void Collect();
    void WriteSamples() const;

    static constexpr size_t SlotCount = 16;
    static constexpr uint32_t ExtraFrames = 120;
    std::array<Slot, SlotCount> slots_;
    std::vector<Sample> samples_;
    std::filesystem::path output_;
    const uint32_t warmupFrames_;
    const uint32_t sampleFrames_;
    uint32_t frame_ = 0;
    uint32_t submitted_ = 0;
    uint32_t rejected_ = 0;
    uint32_t busy_ = 0;
    size_t oldest_ = 0;
    size_t pending_ = 0;
    Slot *active_ = nullptr;
    bool finished_ = false;
};
} // namespace storm
#endif
