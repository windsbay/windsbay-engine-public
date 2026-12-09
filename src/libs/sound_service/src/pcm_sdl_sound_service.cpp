#include "pcm_cue_mixer.hpp"

#include "core.h"
#include "v_file_service.h"
#include "v_sound_service.h"
#include "vma.hpp"

#include <SDL2/SDL_audio.h>
#include <SDL2/SDL_stdinc.h>
#include <SDL2/SDL.h>
#include <filesystem>
#include <fstream>
#include <windows.h>

namespace
{
namespace pcm = windsbay::pcm;

class DeviceLock
{
    SDL_AudioDeviceID device_;

  public:
    explicit DeviceLock(SDL_AudioDeviceID device) : device_(device)
    {
        if (device_)
            SDL_LockAudioDevice(device_);
    }

    ~DeviceLock()
    {
        if (device_)
            SDL_UnlockAudioDevice(device_);
    }

    DeviceLock(const DeviceLock &) = delete;
    DeviceLock &operator=(const DeviceLock &) = delete;
};

std::vector<float> loadPcm(const char *name)
{
    if (!name)
        return {};
    const auto leaf = pcm::cueAssetLeaf(name);
    if (!pcm::validAssetName(leaf))
        return {};
    const auto plain = [](const std::filesystem::path &path, bool directory) {
        const auto attributes = GetFileAttributesW(path.c_str());
        return attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
               ((attributes & FILE_ATTRIBUTE_DIRECTORY) != 0) == directory;
    };
    const std::filesystem::path resource = L"resource";
    const auto soundRoot = resource / L"sounds";
    const auto request = soundRoot / std::string(leaf);
    // Authoring accepts plain files only. Reject junctions and links at the
    // asset boundary, then open a resolved direct child of the sound root.
    if (!plain(resource, true) || !plain(soundRoot, true) || !plain(request, false))
        return {};
    std::error_code ec;
    const auto root = std::filesystem::canonical(soundRoot, ec);
    if (ec)
        return {};
    const auto path = std::filesystem::canonical(request, ec);
    if (ec || path.parent_path() != root || !plain(path, false))
        return {};
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    const auto size = static_cast<std::streamoff>(in.tellg());
    if (size <= 0 || size > static_cast<std::streamoff>(pcm::MaxFileBytes))
        return {};
    std::vector<uint8_t> bytes(static_cast<size_t>(size));
    in.seekg(0, std::ios::beg);
    if (!in.read(reinterpret_cast<char *>(bytes.data()), size))
        return {};
    const auto clip = pcm::readWave(bytes);
    if (clip.samples.empty())
        return {};

    SDL_AudioCVT conversion{};
    if (SDL_BuildAudioCVT(&conversion, AUDIO_S16LSB, static_cast<Uint8>(clip.channels), clip.rate,
                          AUDIO_F32SYS, static_cast<Uint8>(pcm::Channels), pcm::SampleRate) < 0 ||
        conversion.len_mult < 1 || conversion.len_mult > 64)
        return {};
    std::vector<Uint8> scratch(clip.samples.size() * conversion.len_mult);
    std::memcpy(scratch.data(), clip.samples.data(), clip.samples.size());
    conversion.len = static_cast<int>(clip.samples.size());
    conversion.buf = scratch.data();
    if (SDL_ConvertAudio(&conversion) < 0 || conversion.len_cvt <= 0 ||
        size_t(conversion.len_cvt) > scratch.size() || conversion.len_cvt % (sizeof(float) * pcm::Channels))
        return {};
    std::vector<float> values(conversion.len_cvt / sizeof(float));
    std::memcpy(values.data(), scratch.data(), conversion.len_cvt);
    return values;
}

void SDLCALL mixAudio(void *userdata, Uint8 *stream, int byteCount)
{
    if (byteCount <= 0)
        return;
    if (byteCount % sizeof(float))
    {
        std::memset(stream, 0, byteCount);
        return;
    }
    static_cast<pcm::CueMixer *>(userdata)->mix({reinterpret_cast<float *>(stream), size_t(byteCount) / sizeof(float)});
}

uint32_t voiceId(TSD_ID id) { return static_cast<uint32_t>(static_cast<int32_t>(id)); }
} // namespace

// Registers the same public service only when selected by the Windows build.
// No FMOD calls, symbols, replacement DLL or fallback to another driver in a muted QA run.
class SoundService final : public VSoundService
{
    pcm::CueMixer cueMixer_;
    SDL_AudioDeviceID device_{};
    bool ownsAudioSubSystem_{};
    bool enabled_{true};
    bool diagnostic_{};
    unsigned reportedUnsupported_{};
    uint64_t reportedSamples_{};

    enum Unsupported
    {
        Format = 1u << 0,
        Fade = 1u << 1,
        Spatial = 1u << 2,
        Restart = 1u << 3,
        Scheme = 1u << 4,
        Alias = 1u << 5,
        Pitch = 1u << 6,
        Duplicate = 1u << 7,
        InvalidWave = 1u << 8,
        Capacity = 1u << 9,
        Audibility = 1u << 10
    };

    void unsupported(Unsupported key, const char *reason)
    {
        if (!(reportedUnsupported_ & key))
        {
            reportedUnsupported_ |= key;
            core.Trace("WB_PCM_UNSUPPORTED: %s", reason);
        }
    }

    bool unavailable(const char *why)
    {
        core.Trace("WB_PCM_UNAVAILABLE: %s", why);
        return true; // Known service exists, but no unsupported playback is reported as successful.
    }

  public:
    ~SoundService() override
    {
        if (device_)
            SDL_CloseAudioDevice(device_);
        if (ownsAudioSubSystem_)
            SDL_QuitSubSystem(SDL_INIT_AUDIO);
    }

    bool Init() override
    {
        soundStatistics = {};
        if (const auto ini = fio->OpenIniFile(core.EngineIniFileName()))
            diagnostic_ = ini->GetInt("sound", "diagnostic_no_sound", 0) != 0;
        const char *driverPreference = SDL_getenv("SDL_AUDIODRIVER");
        if (diagnostic_ && (!driverPreference || std::string_view(driverPreference) != "dummy"))
            return unavailable("muted diagnostics require SDL_AUDIODRIVER=dummy; did not open a device");
        if (SDL_InitSubSystem(SDL_INIT_AUDIO) != 0)
            return unavailable(SDL_GetError());
        ownsAudioSubSystem_ = true;
        const char *driver = SDL_GetCurrentAudioDriver();
        if (diagnostic_ && (!driver || std::string_view(driver) != "dummy"))
            return unavailable("SDL did not select its dummy driver; did not open a device");

        SDL_AudioSpec desired{};
        desired.freq = pcm::SampleRate;
        desired.format = AUDIO_F32SYS;
        desired.channels = pcm::Channels;
        desired.samples = 512;
        desired.callback = mixAudio;
        desired.userdata = &cueMixer_;
        device_ = SDL_OpenAudioDevice(nullptr, 0, &desired, nullptr, 0);
        if (!device_)
            return unavailable(SDL_GetError());
        SDL_PauseAudioDevice(device_, 0);
        core.Trace("WB_PCM_READY driver=%s muted=%d one_shot_pcm=1 streaming=0 spatial=0 looping=0 fades=0",
                   driver ? driver : "unknown", (driver && std::string_view(driver) == "dummy") ? 1 : 0);
        return true;
    }

    uint32_t RunSection() override { return SECTION_EXECUTE; }

    void RunStart() override
    {
        if (!diagnostic_ || !device_)
            return;
        pcm::MixStats stats;
        {
            const DeviceLock lock(device_);
            stats = cueMixer_.stats();
        }
        // Log evidence outside the SDL audio callback; do not capture audio or log every frame.
        if (stats.nonzeroSamples && (!reportedSamples_ || stats.nonzeroSamples - reportedSamples_ >= 8192))
        {
            reportedSamples_ = stats.nonzeroSamples;
            core.Trace("WB_PCM_MIX callbacks=%llu nonzero=%llu peak=%u",
                       static_cast<unsigned long long>(stats.callbacks),
                       static_cast<unsigned long long>(stats.nonzeroSamples), stats.peak);
        }
    }

    TSD_ID SoundPlay(const char *name, eSoundType type, eVolumeType category, bool prepared, bool looped,
                     bool cached, int32_t milliseconds, const CVECTOR *, float, float, int32_t loopPause,
                     float amount, int32_t) override
    {
        if (type != PCM_STEREO || category < VOLUME_FX || category > VOLUME_SPEECH ||
            looped || cached || loopPause != 0)
        {
            unsupported(Format, "expected a plain 2D PCM WAV one-shot; streaming, 3D, loops and cache modes are unavailable");
            return SOUND_INVALID_ID;
        }
        if (milliseconds != 0)
        {
            unsupported(Fade, "timed fades are unavailable; request an immediate start or stop");
            return SOUND_INVALID_ID;
        }
        if (!device_ || !enabled_)
            return SOUND_INVALID_ID;

        auto samples = loadPcm(name);
        if (samples.empty())
        {
            unsupported(InvalidWave, "only resource/sounds lowercase 16-bit mono/stereo PCM WAV at 8-48kHz up to 15s");
            return SOUND_INVALID_ID;
        }
        uint32_t id;
        {
            const DeviceLock lock(device_);
            id = cueMixer_.play(std::move(samples), unsigned(category - VOLUME_FX), amount, prepared);
        }
        if (!id)
            unsupported(Capacity, "PCM voice or sample memory limit reached");
        else if (diagnostic_)
            core.Trace("WB_PCM_PLAY id=%u prepared=%d", id, prepared ? 1 : 0);
        return TSD_ID(id);
    }

    TSD_ID SoundDuplicate(TSD_ID) override
    {
        unsupported(Duplicate, "duplicate an authored cue by explicitly triggering another one-shot");
        return SOUND_INVALID_ID;
    }

    void SoundSet3DParam(TSD_ID, eSoundMessage, const void *) override
    {
        unsupported(Spatial, "3D positioning is unavailable in the 2D PCM backend");
    }

    void SoundStop(TSD_ID id, int32_t milliseconds) override
    {
        if (milliseconds != 0)
        {
            unsupported(Fade, "timed fades are unavailable; request an immediate start or stop");
            return;
        }
        {
            const DeviceLock lock(device_);
            cueMixer_.stop(voiceId(id));
        }
        if (diagnostic_)
            core.Trace("WB_PCM_STOP id=%u", voiceId(id));
    }

    void SoundRelease(TSD_ID id) override { SoundStop(id, 0); }

    void SoundSetVolume(TSD_ID id, float amount) override
    {
        const DeviceLock lock(device_);
        cueMixer_.volume(voiceId(id), amount);
    }

    bool SoundIsPlaying(TSD_ID id) override
    {
        const DeviceLock lock(device_);
        return cueMixer_.active(voiceId(id));
    }

    uint32_t SoundGetAudibility(TSD_ID) override
    {
        unsupported(Audibility, "per-voice audibility reporting is unavailable");
        return 0;
    }

    float SoundGetPosition(TSD_ID id) override
    {
        const DeviceLock lock(device_);
        return cueMixer_.position(voiceId(id));
    }

    void SoundRestart(TSD_ID) override { unsupported(Restart, "seeking/restarting is unavailable; trigger a new one-shot"); }
    void SoundResume(TSD_ID id, int32_t milliseconds) override
    {
        if (milliseconds != 0)
        {
            unsupported(Fade, "timed fades are unavailable; request an immediate resume");
            return;
        }
        bool resumed;
        {
            const DeviceLock lock(device_);
            resumed = cueMixer_.resume(voiceId(id));
        }
        // Authored trigger audio prepares the voice, sets its gain, then resumes.
        if (resumed && diagnostic_)
            core.Trace("WB_PCM_RESUME id=%u", voiceId(id));
    }

    void SetMasterVolume(float fx, float music, float speech) override
    {
        const DeviceLock lock(device_);
        cueMixer_.master(fx, music, speech);
    }

    void GetMasterVolume(float *fx, float *music, float *speech) override
    {
        const DeviceLock lock(device_);
        const auto levels = cueMixer_.master();
        if (fx)
            *fx = levels[0];
        if (music)
            *music = levels[1];
        if (speech)
            *speech = levels[2];
    }

    void SetPitch(float pitch) override
    {
        if (pitch != 1.0f)
            unsupported(Pitch, "pitch changes are unavailable");
    }
    float GetPitch() override { return 1.0f; }

    void SetCameraPosition(const CVECTOR &) override {}
    void SetCameraOrientation(const CVECTOR &, const CVECTOR &) override {}

    void ResetScheme() override { unsupported(Scheme, "legacy ambient schemes are unavailable"); }
    bool SetScheme(const char *) override
    {
        ResetScheme();
        return false;
    }
    bool AddScheme(const char *name) override { return SetScheme(name); }
    void LoadAliasFile(const char *) override { unsupported(Alias, "legacy aliases are unavailable"); }

    void SetEnabled(bool enabled) override
    {
        enabled_ = enabled;
        if (!enabled_)
        {
            const DeviceLock lock(device_);
            cueMixer_.stop(0);
        }
    }

    void SetActiveWithFade(bool active) override
    {
        // Device focus pauses playback immediately; there is no timed fade implementation.
        if (device_)
            SDL_PauseAudioDevice(device_, !active);
    }
};

CREATE_SERVICE(SoundService)
