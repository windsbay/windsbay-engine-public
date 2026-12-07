#pragma once

namespace storm
{
struct RuntimeIdentity
{
    const char *windowTitle;
    const char *dataDirectory;
    const char *organization;
};

const RuntimeIdentity &GetRuntimeIdentity();
} // namespace storm
