#include "runtime_identity.h"

#ifdef _WIN32
#include "fs.h"

#include <memory>
#include <stdexcept>
#include <string>

fs::path fs::GetStashPath()
{
    static const path stash = []() -> path {
#ifdef WINDSBAY_RUNTIME_IDENTITY
        constexpr auto variable = L"WINDSBAY_PROFILE_DIR";
        const auto capacity = GetEnvironmentVariableW(variable, nullptr, 0);
        if (capacity > 1)
        {
            std::wstring value(capacity, L'\0');
            const auto length = GetEnvironmentVariableW(variable, value.data(), capacity);
            if (length == 0 || length >= capacity)
                throw std::runtime_error("Unable to read WINDSBAY_PROFILE_DIR.");
            value.resize(length);

            path directory(value);
            if (!directory.is_absolute())
                throw std::invalid_argument("WINDSBAY_PROFILE_DIR must be an absolute Windows path.");
            return directory;
        }
#endif
        wchar_t *value = nullptr;
        const auto result = SHGetKnownFolderPath(FOLDERID_Documents, KF_FLAG_SIMPLE_IDLIST, nullptr, &value);
        const std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> documents(value, CoTaskMemFree);
        if (FAILED(result) || !documents)
            throw std::runtime_error("Unable to resolve the Windows Documents directory.");
        return path(documents.get()) / "My Games" / storm::GetRuntimeIdentity().dataDirectory;
    }();
    return stash;
}
#endif

const storm::RuntimeIdentity &storm::GetRuntimeIdentity()
{
#ifdef WINDSBAY_RUNTIME_IDENTITY
    static constexpr RuntimeIdentity identity{"WindsBay Engine", "WindsBay Engine", "WindsBay"};
#else
    static constexpr RuntimeIdentity identity{"Sea Dogs", "Sea Dogs", "Akella"};
#endif
    return identity;
}
