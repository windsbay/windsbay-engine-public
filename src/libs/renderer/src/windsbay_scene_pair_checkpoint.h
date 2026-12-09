#pragma once

// A small independent record using the quest storage primitives, not its schema.
#include "windsbay_quest_save.h"

#include <algorithm>
#include <charconv>
#include <cstdint>
#include <optional>
#include <string_view>

namespace windsbay::pair_checkpoint
{
enum Status : int { Missing = 0, Loaded = 1, Invalid = -1, Foreign = -2, Unavailable = -3, Stale = -4 };

struct Identity
{
    std::string project, layout, event;
    bool operator==(const Identity &) const = default;
};

struct Record
{
    Identity identity;
    std::string scene;
    int revision = 0;
    int progress = 0;
};

inline bool Name(std::string_view value)
{
    if (value.empty() || value.size() > 64 || value.front() < 'a' || value.front() > 'z')
        return false;
    bool dash = false;
    for (const char c : value)
    {
        if (c == '-')
        {
            if (dash) return false;
            dash = true;
        }
        else
        {
            if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')))
                return false;
            dash = false;
        }
    }
    return !dash;
}

inline bool Valid(const Identity &id)
{
    return Name(id.project) && Name(id.event) && id.layout.size() == 64 &&
        std::ranges::all_of(id.layout, [](char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); });
}

inline constexpr int MaxRevision = 1000000000;
inline constexpr auto Version = "WINDSBAY-PAIR-CHECKPOINT-1";
inline bool Valid(const Record &record)
{
    return Valid(record.identity) && (record.scene == "primary" || record.scene == "alternate") &&
        record.revision > 0 && record.revision <= MaxRevision && (record.progress == 0 || record.progress == 1);
}

inline std::string Serialize(const Record &record)
{
    const auto body = std::string(Version) + " " + record.identity.project + " " + record.identity.layout + " " +
        record.identity.event + " " + record.scene + " " + std::to_string(record.revision) +
        " " + std::to_string(record.progress) + "\n";
    // Accidental corruption check only. This is not a signature or anti-rollback service.
    uint32_t hash = 2166136261u;
    for (const unsigned char byte : body)
        hash = (hash ^ byte) * 16777619u;
    char digits[8];
    const auto result = std::to_chars(digits, digits + sizeof(digits), hash, 16);
    return body + std::string(8 - (result.ptr - digits), '0') + std::string(digits, result.ptr) + "\n";
}

inline Status Inspect(const std::filesystem::path &path, const Identity &identity, Record &output)
{
    using namespace quest_save::detail;
    output = {};
    std::string text;
    const auto read = ReadFile(path, text);
    if (read == ReadResult::missing) return Missing;
    if (read != ReadResult::read) return Invalid;
    Record parsed;
    std::string version;
    std::istringstream input(text);
    input.imbue(std::locale::classic());
    if (!(input >> version >> parsed.identity.project >> parsed.identity.layout >> parsed.identity.event >> parsed.scene) ||
        version != Version || !ReadNumber(input, parsed.revision) || !ReadNumber(input, parsed.progress) ||
        !Valid(parsed) || Serialize(parsed) != text)
        return Invalid;
    if (parsed.identity != identity) return Foreign;
    output = std::move(parsed);
    return Loaded;
}

#ifdef _WIN32
inline bool Plain(const std::filesystem::path &path, bool directory)
{
    const auto flags = GetFileAttributesW(path.c_str());
    return flags != INVALID_FILE_ATTRIBUTES && (flags & FILE_ATTRIBUTE_REPARSE_POINT) == 0 &&
        ((flags & FILE_ATTRIBUTE_DIRECTORY) != 0) == directory;
}

inline bool PlainDirectories(std::filesystem::path path)
{
    for (;;)
    {
        if (!Plain(path, true)) return false;
        const auto parent = path.parent_path();
        if (parent == path) return true;
        if (parent.empty()) return false;
        path = parent;
    }
}

inline std::optional<std::filesystem::path> OwnedProfile(const std::filesystem::path &stash, const Identity &id)
{
    if (!Valid(id)) return {};
    constexpr auto variable = L"WINDSBAY_PROFILE_DIR";
    const auto count = GetEnvironmentVariableW(variable, nullptr, 0);
    if (count < 2 || count > 32767) return {};
    std::wstring name(count, L'\0');
    const auto size = GetEnvironmentVariableW(variable, name.data(), count);
    if (size == 0 || size >= count) return {};
    name.resize(size);
    const auto selected = std::filesystem::path(name);
    // Never use the engine's Documents fallback, a different profile, or
    // an arbitrary caller path. This is the ordinary launcher instance layout.
    if (!selected.is_absolute() || selected.root_name().native().size() != 2 ||
        selected != stash || selected.lexically_normal() != selected ||
        selected.filename() != L"profile" || !PlainDirectories(selected))
        return {};
    const auto marker = selected.parent_path() / L".windsbay-project";
    if (!Plain(marker, false)) return {};
    std::string owner;
    if (quest_save::detail::ReadFile(marker, owner) != quest_save::detail::ReadResult::read ||
        owner != "WindsBay Project 1 " + id.project) return {};
    return selected;
}

class SaveLock
{
  public:
    explicit SaveLock(const std::filesystem::path &path)
    {
        file_ = CreateFileW(path.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
        if (file_ == INVALID_HANDLE_VALUE) return;
        BY_HANDLE_FILE_INFORMATION info{};
        if (!GetFileInformationByHandle(file_, &info) || info.nFileSizeHigh || info.nFileSizeLow ||
            (info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY)))
        {
            CloseHandle(file_);
            file_ = INVALID_HANDLE_VALUE;
        }
    }
    ~SaveLock() { if (file_ != INVALID_HANDLE_VALUE) CloseHandle(file_); }
    SaveLock(const SaveLock &) = delete;
    SaveLock &operator=(const SaveLock &) = delete;
    explicit operator bool() const { return file_ != INVALID_HANDLE_VALUE; }

  private:
    HANDLE file_ = INVALID_HANDLE_VALUE;
};

inline constexpr auto FileName = L"WindsBayPairCheckpoint-1.state";

inline int Read(const std::filesystem::path &stash, const Identity &id, Record &output)
{
    output = {};
    const auto profile = OwnedProfile(stash, id);
    if (!profile) return Unavailable;
    const auto save = *profile / L"SaveData";
    std::error_code error;
    const auto status = std::filesystem::symlink_status(save, error);
    if (error == std::errc::no_such_file_or_directory || status.type() == std::filesystem::file_type::not_found)
        return Missing;
    if (error || !Plain(save, true)) return Unavailable;
    const auto path = save / FileName;
    auto attributes = GetFileAttributesW(path.c_str());
    if (attributes != INVALID_FILE_ATTRIBUTES &&
        (attributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY))) return Invalid;
    return Inspect(path, id, output);
}

inline int Commit(const std::filesystem::path &stash, Record desired, int expected)
{
    if (expected < 0 || expected >= MaxRevision) return Invalid;
    desired.revision = expected + 1;
    if (!Valid(desired)) return Invalid;
    const auto profile = OwnedProfile(stash, desired.identity);
    if (!profile) return Unavailable;
    const auto save = *profile / L"SaveData";
    std::error_code error;
    std::filesystem::create_directory(save, error);
    if (error || !Plain(save, true)) return Unavailable;
    const SaveLock lock(save / L".windsbay-pair-checkpoint.lock");
    if (!lock) return Unavailable;
    Record current;
    // Serialize the entire disk read / compare / durable replacement, including
    // writers in different ordinary native processes using this contract.
    const auto read = Read(stash, desired.identity, current);
    if (read != Missing && read != Loaded) return read;
    if ((read == Missing && expected != 0) || (read == Loaded && current.revision != expected)) return Stale;
    if (read == Loaded && desired.progress < current.progress) return Invalid;
    return quest_save::detail::ReplaceFile(save / FileName, Serialize(desired)) ? desired.revision : Unavailable;
}
#else
inline int Read(const std::filesystem::path &, const Identity &, Record &output) { output = {}; return Unavailable; }
inline int Commit(const std::filesystem::path &, Record, int) { return Unavailable; }
#endif
} // namespace windsbay::pair_checkpoint
