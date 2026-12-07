#pragma once

#include <filesystem>

#include "runtime_identity.h"

#ifdef _WIN32 // SHGetKnownFolderPath
#include <ShlObj.h>
#else
#include <SDL2/SDL.h>
#endif

/* Filesystem proxy */
namespace fs
{
using namespace std::filesystem;

#ifdef _WIN32
path GetStashPath();
#else
inline path GetStashPath()
{
    static path stash;
    if (stash.empty())
    {
        const auto &identity = storm::GetRuntimeIdentity();
        stash = SDL_GetPrefPath(identity.organization, identity.dataDirectory);
    }
    return stash;
}
#endif

inline path GetLogsPath()
{
    return GetStashPath() / "Logs";
}

inline path GetSaveDataPath()
{
    return GetStashPath() / "SaveData";
}

inline path GetScreenshotsPath()
{
    return GetStashPath() / "Screenshots";
}

constexpr char ENGINE_INI_FILE_NAME[] = "engine.ini";
} // namespace fs
