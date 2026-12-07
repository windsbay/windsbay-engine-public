#pragma once

#include <array>
#include <atomic>
#include <cerrno>
#include <cmath>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <locale>
#include <sstream>
#include <string>
#include <system_error>

#ifdef _WIN32
#include <windows.h>
#else
#include <fcntl.h>
#include <unistd.h>
#endif

namespace windsbay::quest_save
{
struct Slot
{
    int id = 0;
    int count = 0;
};

struct State
{
    float heroX = 0, heroZ = 0, heroYaw = 0;
    float boatX = 0, boatZ = 0, boatYaw = 0;
    int aboard = 0, questProgress = 0, sourceClaimed = 0, rewardPaid = 0;
    std::array<Slot, 6> slots{};
    int routePhase = 0, markersPassed = 0;
};

enum class LoadResult
{
    loaded,
    legacy,
    missing,
    invalid
};

// WB-RM-1801: separate diagnostics from the durable writer and omit file paths.
struct SaveTimings
{
    double prepareMs = 0, createMs = 0, writeMs = 0, flushMs = 0, closeMs = 0, replaceMs = 0;
    unsigned attempts = 0;
};

namespace detail
{
constexpr auto currentVersion = "WINDSBAY-SAVE-2";
constexpr auto legacyVersion = "WINDSBAY-HARBOR-1";
constexpr auto sliceVersion = "WINDSBAY-SLICE-1";
constexpr std::size_t maxSaveBytes = 1024;

inline bool InRange(float value, float min, float max)
{
    return value >= min && value <= max;
}

inline bool Valid(const State &state)
{
    if (!InRange(state.boatX, -25.0f, 25.0f) || !InRange(state.boatZ, -50.0f, -3.0f) ||
        !InRange(state.boatYaw, -6.284f, 6.284f) || !InRange(state.heroX, -25.0f, 25.0f) ||
        !InRange(state.heroZ, -50.0f, 8.0f) || !std::isfinite(state.heroYaw) ||
        (state.aboard != 0 && state.aboard != 1) || state.questProgress < 0 || state.questProgress > 3 ||
        (state.sourceClaimed != 0 && state.sourceClaimed != 1) ||
        state.rewardPaid != (state.questProgress == 3 ? 1 : 0) ||
        (state.questProgress == 0 && state.sourceClaimed != 0) ||
        (state.questProgress >= 2 && state.sourceClaimed != 1))
        return false;

    for (const auto &slot : state.slots)
    {
        if (slot.id == 0 && slot.count == 0)
            continue;
        if (slot.id < 1 || slot.id > 4 || slot.count < 1 || slot.count > 4)
            return false;
    }

    return true;
}

enum class ReadResult
{
    read,
    missing,
    invalid
};

inline ReadResult ReadFile(const std::filesystem::path &path, std::string &text)
{
    std::error_code error;
    const auto status = std::filesystem::symlink_status(path, error);
    if (error == std::errc::no_such_file_or_directory || status.type() == std::filesystem::file_type::not_found)
        return ReadResult::missing;
    if (error || !std::filesystem::is_regular_file(status))
        return ReadResult::invalid;

    std::ifstream input(path, std::ios::binary);
    if (!input)
        return ReadResult::invalid;
    std::array<char, maxSaveBytes + 1> bytes;
    input.read(bytes.data(), bytes.size());
    const auto size = static_cast<std::size_t>(input.gcount());
    if (input.bad() || !input.eof() || size > maxSaveBytes)
        return ReadResult::invalid;
    text.assign(bytes.data(), size);
    return ReadResult::read;
}

template <typename Number> bool ReadNumber(std::istringstream &input, Number &value)
{
    std::string token;
    if (!(input >> token))
        return false;
    std::istringstream number(token);
    number.imbue(std::locale::classic());
    return (number >> value) && number.peek() == std::char_traits<char>::eof();
}

inline bool ReadState(std::istringstream &input, const char *expectedVersion, State &state)
{
    std::string version;
    if (!(input >> version) || version != expectedVersion ||
        !ReadNumber(input, state.heroX) || !ReadNumber(input, state.heroZ) || !ReadNumber(input, state.heroYaw) ||
        !ReadNumber(input, state.boatX) || !ReadNumber(input, state.boatZ) || !ReadNumber(input, state.boatYaw) ||
        !ReadNumber(input, state.aboard) || !ReadNumber(input, state.questProgress) ||
        !ReadNumber(input, state.sourceClaimed) || !ReadNumber(input, state.rewardPaid))
        return false;
    for (auto &slot : state.slots)
        if (!ReadNumber(input, slot.id) || !ReadNumber(input, slot.count))
            return false;
    return Valid(state);
}

inline bool ValidSlice(const State &state)
{
    if (!Valid(state) || state.routePhase < 0 || state.routePhase > 3 ||
        state.markersPassed < 0 || state.markersPassed > 7)
        return false;
    switch (state.routePhase)
    {
    case 0:
        return state.aboard == 0 && state.markersPassed == 0 && state.questProgress <= 2;
    case 1:
        return state.questProgress == 2 && (state.aboard == 1 || state.markersPassed == 0);
    case 2:
        return state.aboard == 0 && state.markersPassed == 7 && state.questProgress == 2;
    case 3:
        return state.aboard == 0 && state.markersPassed == 7 && state.questProgress == 3;
    }
    return false;
}

inline bool ParseCurrent(const std::string &text, State &state)
{
    std::istringstream input(text);
    input.imbue(std::locale::classic());
    return ReadState(input, currentVersion, state) && (input >> std::ws).eof();
}

inline void WriteState(std::ostringstream &output, const char *version, const State &state)
{
    output.imbue(std::locale::classic());
    output << version << std::setprecision(std::numeric_limits<float>::max_digits10)
           << ' ' << state.heroX << ' ' << state.heroZ << ' ' << state.heroYaw
           << ' ' << state.boatX << ' ' << state.boatZ << ' ' << state.boatYaw
           << ' ' << state.aboard << ' ' << state.questProgress << ' ' << state.sourceClaimed << ' ' << state.rewardPaid;
    for (const auto &slot : state.slots)
        output << ' ' << slot.id << ' ' << slot.count;
}

inline bool ParseLegacy(const std::string &text, State &state)
{
    std::istringstream input(text);
    input.imbue(std::locale::classic());
    std::string version;
    float occupied;
    if (text.size() > 512 || !(input >> version) || version != legacyVersion ||
        !ReadNumber(input, state.boatX) || !ReadNumber(input, state.boatZ) || !ReadNumber(input, state.boatYaw) ||
        !ReadNumber(input, occupied) || !ReadNumber(input, state.heroX) || !ReadNumber(input, state.heroZ) ||
        !(input >> std::ws).eof() || (occupied != 0.0f && occupied != 1.0f) || state.heroZ > 0.0f)
        return false;
    state.aboard = static_cast<int>(occupied);
    return Valid(state);
}

inline bool ReplaceFile(const std::filesystem::path &path, const std::string &text, SaveTimings *times = nullptr)
{
    static std::atomic<unsigned long long> sequence{0};
#ifdef _WIN32
    using Clock = std::chrono::steady_clock;
    const auto now = [times] { return times ? Clock::now() : Clock::time_point{}; };
    const auto mark = [times](double SaveTimings::*field, Clock::time_point start) {
        if (times)
            times->*field += std::chrono::duration<double, std::milli>(Clock::now() - start).count();
    };
    auto start = now();
#else
    (void)times;
#endif
    std::error_code error;
    if (!path.parent_path().empty())
        std::filesystem::create_directories(path.parent_path(), error);
#ifdef _WIN32
    mark(&SaveTimings::prepareMs, start);
#endif
    if (error)
        return false;

#ifdef _WIN32
    const auto processId = GetCurrentProcessId();
#else
    const auto processId = getpid();
#endif
    for (int attempt = 0; attempt < 32; ++attempt)
    {
        auto pending = path;
        pending += "." + std::to_string(processId) + "." + std::to_string(sequence.fetch_add(1)) + ".pending";
#ifdef _WIN32
        if (times)
            ++times->attempts;
        start = now();
        const auto file = CreateFileW(pending.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        const auto code = file == INVALID_HANDLE_VALUE ? GetLastError() : ERROR_SUCCESS;
        mark(&SaveTimings::createMs, start);
        if (file == INVALID_HANDLE_VALUE)
        {
            if (code == ERROR_FILE_EXISTS || code == ERROR_ALREADY_EXISTS)
                continue;
            return false;
        }
        DWORD written = 0;
        const auto size = static_cast<DWORD>(text.size());
        start = now();
        const bool writtenAll = ::WriteFile(file, text.data(), size, &written, nullptr) && written == size;
        mark(&SaveTimings::writeMs, start);
        start = now();
        const bool flushed = writtenAll && FlushFileBuffers(file);
        mark(&SaveTimings::flushMs, start);
        start = now();
        const bool closed = CloseHandle(file);
        mark(&SaveTimings::closeMs, start);
        start = now();
        const bool replaced = flushed && closed &&
            MoveFileExW(pending.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
        mark(&SaveTimings::replaceMs, start);
        if (replaced)
            return true;
#else
        const int file = open(pending.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600);
        if (file < 0)
        {
            if (errno == EEXIST)
                continue;
            return false;
        }
        const bool flushed = write(file, text.data(), text.size()) == static_cast<ssize_t>(text.size()) &&
                             fsync(file) == 0;
        const bool closed = close(file) == 0;
        if (flushed && closed)
        {
            std::filesystem::rename(pending, path, error);
            if (!error)
                return true;
        }
#endif
        std::filesystem::remove(pending, error);
        return false;
    }
    return false;
}
} // namespace detail

inline LoadResult Load(const std::filesystem::path &current, const std::filesystem::path &legacy, State &state)
{
    std::string text;
    const auto read = detail::ReadFile(current, text);
    if (read == detail::ReadResult::invalid)
        return LoadResult::invalid;
    if (read == detail::ReadResult::read)
    {
        State parsed;
        if (!detail::ParseCurrent(text, parsed))
            return LoadResult::invalid;
        state = parsed;
        return LoadResult::loaded;
    }

    const auto readLegacy = detail::ReadFile(legacy, text);
    if (readLegacy == detail::ReadResult::missing)
        return LoadResult::missing;
    auto parsed = state;
    if (readLegacy != detail::ReadResult::read || !detail::ParseLegacy(text, parsed))
        return LoadResult::invalid;
    state = parsed;
    return LoadResult::legacy;
}

inline bool Save(const std::filesystem::path &current, const State &state)
{
    if (!detail::Valid(state))
        return false;

    std::ostringstream output;
    detail::WriteState(output, detail::currentVersion, state);
    output << '\n';
    return output && detail::ReplaceFile(current, output.str());
}

inline LoadResult LoadSlice(const std::filesystem::path &path, State &state)
{
    std::string text;
    const auto read = detail::ReadFile(path, text);
    if (read == detail::ReadResult::missing)
        return LoadResult::missing;
    if (read != detail::ReadResult::read)
        return LoadResult::invalid;
    State parsed;
    std::istringstream input(text);
    input.imbue(std::locale::classic());
    if (!detail::ReadState(input, detail::sliceVersion, parsed) ||
        !detail::ReadNumber(input, parsed.routePhase) || !detail::ReadNumber(input, parsed.markersPassed) ||
        !(input >> std::ws).eof() || !detail::ValidSlice(parsed))
        return LoadResult::invalid;
    state = parsed;
    return LoadResult::loaded;
}

inline bool SaveSlice(const std::filesystem::path &path, const State &state, SaveTimings *times = nullptr)
{
    if (!detail::ValidSlice(state))
        return false;
    std::ostringstream output;
    detail::WriteState(output, detail::sliceVersion, state);
    output << ' ' << state.routePhase << ' ' << state.markersPassed << '\n';
    return output && detail::ReplaceFile(path, output.str(), times);
}
} // namespace windsbay::quest_save
