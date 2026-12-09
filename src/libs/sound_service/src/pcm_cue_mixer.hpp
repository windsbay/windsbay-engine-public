#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <span>
#include <string_view>
#include <utility>
#include <vector>

namespace windsbay::pcm
{
inline constexpr unsigned SampleRate = 48000;
inline constexpr size_t Channels = 2;
inline constexpr size_t MaxFileBytes = 4 * 1024 * 1024;
inline constexpr size_t MaxSeconds = 15;
inline constexpr size_t MaxVoices = 32;
inline constexpr size_t MaxRetainedSamples = SampleRate * Channels * 60;

// The scene exporter prefixes ".\" to bypass alias resolution on FMOD.
// Consume at most one exact exporter marker; never normalize traversal.
inline std::string_view cueAssetLeaf(std::string_view name)
{
    return name.starts_with(".\\") ? name.substr(2) : name;
}

inline bool validAssetName(std::string_view name)
{
    if (name.size() < 5 || name.size() > 52 || !name.ends_with(".wav") || name[0] < 'a' || name[0] > 'z')
        return false;
    return std::all_of(name.begin(), name.end() - 4, [](char c) {
        return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-';
    });
}

struct WaveView
{
    std::span<const uint8_t> samples;
    unsigned rate{};
    unsigned channels{};
};

inline WaveView readWave(std::span<const uint8_t> bytes)
{
    const auto tag = [bytes](size_t i, const char *name) { return std::memcmp(bytes.data() + i, name, 4) == 0; };
    const auto word = [bytes](size_t i) {
        return unsigned(bytes[i]) | (unsigned(bytes[i + 1]) << 8);
    };
    const auto dword = [&word](size_t i) { return uint32_t(word(i)) | (uint32_t(word(i + 2)) << 16); };
    if (bytes.size() < 12 || bytes.size() > MaxFileBytes || !tag(0, "RIFF") || !tag(8, "WAVE") ||
        dword(4) != bytes.size() - 8)
        return {};

    WaveView result;
    bool foundFormat = false;
    for (size_t i = 12; i < bytes.size();)
    {
        if (bytes.size() - i < 8)
            return {};
        const size_t n = dword(i + 4);
        const size_t start = i + 8;
        if (n > bytes.size() - start || (n & 1) > bytes.size() - start - n)
            return {};

        if (tag(i, "fmt "))
        {
            if (foundFormat || n < 16 || word(start) != 1 || word(start + 14) != 16)
                return {};
            result.channels = word(start + 2);
            result.rate = dword(start + 4);
            if ((result.channels != 1 && result.channels != 2) || result.rate < 8000 || result.rate > SampleRate ||
                word(start + 12) != result.channels * 2 || dword(start + 8) != result.rate * result.channels * 2)
                return {};
            foundFormat = true;
        }
        else if (tag(i, "data"))
        {
            if (!foundFormat || !result.samples.empty() || !n || n % (result.channels * 2) ||
                n / (result.channels * 2) > result.rate * MaxSeconds)
                return {};
            result.samples = bytes.subspan(start, n);
        }
        i = start + n + (n & 1);
    }
    return result;
}

inline float gain(float value)
{
    return std::isfinite(value) ? std::clamp(value, 0.0f, 1.0f) : 0.0f;
}

struct MixStats
{
    uint64_t callbacks{};
    uint64_t nonzeroSamples{};
    unsigned peak{};
};

struct Voice
{
    std::vector<float> samples;
    size_t cursor{};
    uint32_t handle{};
    uint16_t generation{};
    unsigned category{};
    float volume{1.0f};
    bool live{};
    bool playing{};
};

// The device owns synchronization. No allocation, locks, logging or I/O in mix().
class CueMixer
{
    std::array<Voice, MaxVoices> voices_;
    std::array<float, 3> master_{0.5f, 0.5f, 0.5f};
    MixStats stats_;

    Voice *lookup(uint32_t handle)
    {
        const auto slot = handle & 0xFFFF;
        if (slot == 0 || slot > voices_.size())
            return nullptr;
        auto &voice = voices_[slot - 1];
        return voice.handle == handle ? &voice : nullptr;
    }

  public:
    uint32_t play(std::vector<float> &&samples, unsigned category, float volume, bool prepared = false)
    {
        if (category >= master_.size() || samples.empty() || samples.size() % Channels ||
            samples.size() > SampleRate * Channels * MaxSeconds)
            return 0;
        // Reclamation is on the caller thread under the device lock, never in the callback.
        size_t retained = 0;
        for (auto &voice : voices_)
        {
            if (!voice.live)
                std::vector<float>().swap(voice.samples);
            retained += voice.samples.size();
        }
        if (retained + samples.size() > MaxRetainedSamples)
            return 0;

        for (size_t i = 0; i < voices_.size(); ++i)
        {
            auto &voice = voices_[i];
            // IDs must not alias an earlier still-referenced cue even when a slot is reused.
            if (voice.live || voice.generation == 0x7FFF)
                continue;
            voice.handle = (uint32_t(++voice.generation) << 16) | uint32_t(i + 1);
            voice.samples.swap(samples);
            voice.cursor = 0;
            voice.category = category;
            voice.volume = gain(volume);
            voice.live = true;
            voice.playing = !prepared;
            return voice.handle;
        }
        return 0;
    }

    void stop(uint32_t handle)
    {
        if (handle == 0)
        {
            for (auto &voice : voices_)
                voice.live = voice.playing = false;
        }
        else if (auto *voice = lookup(handle))
            voice->live = voice->playing = false;
    }

    bool resume(uint32_t handle)
    {
        if (auto *voice = lookup(handle); voice && voice->live)
        {
            voice->playing = true;
            return true;
        }
        return false;
    }

    void volume(uint32_t handle, float level)
    {
        if (handle == 0)
        {
            for (auto &voice : voices_)
                if (voice.live)
                    voice.volume = gain(level);
        }
        else if (auto *voice = lookup(handle))
            voice->volume = gain(level);
    }

    bool active(uint32_t handle)
    {
        if (const auto *voice = lookup(handle))
            return voice->live;
        return false;
    }

    float position(uint32_t handle)
    {
        if (const auto *voice = lookup(handle); voice && voice->playing)
            return float(voice->cursor / Channels) / SampleRate;
        return 0.0f;
    }

    void master(float fx, float music, float speech)
    {
        master_ = {gain(fx), gain(music), gain(speech)};
    }

    std::array<float, 3> master() const { return master_; }
    MixStats stats() const { return stats_; }

    void mix(std::span<float> output)
    {
        std::fill(output.begin(), output.end(), 0.0f);
        const auto sampleCount = output.size() - output.size() % Channels;
        for (auto &voice : voices_)
        {
            if (!voice.playing)
                continue;
            const size_t count = std::min(sampleCount, voice.samples.size() - voice.cursor);
            const float scale = voice.volume * master_[voice.category];
            for (size_t i = 0; i < count; ++i)
                output[i] += voice.samples[voice.cursor + i] * scale;
            voice.cursor += count;
            if (voice.cursor == voice.samples.size())
                voice.live = voice.playing = false;
        }
        ++stats_.callbacks;
        for (auto &sample : output)
        {
            sample = std::clamp(sample, -1.0f, 1.0f);
            if (sample != 0.0f)
                ++stats_.nonzeroSamples;
            stats_.peak = std::max(stats_.peak, unsigned(std::fabs(sample) * 32767.0f));
        }
    }
};
} // namespace windsbay::pcm
