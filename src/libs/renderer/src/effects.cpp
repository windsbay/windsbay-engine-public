#include "utf8.h"
#ifdef _WIN32 // Effects
#include "effects.h"

#include "core.h"

#include <algorithm>
#include <cctype>

Effects::Effects(IDirect3DDevice9 *)
{
}

Effects::~Effects() = default;

void Effects::setDevice(IDirect3DDevice9 *)
{
}

void Effects::compile(const char *fxPath)
{
    // Storm FX9 assets are not compiled by the D3D11 renderer.
    core.Trace("Skipping retired FX9 technique: %s", fxPath);
}

void Effects::release()
{
}

bool Effects::begin(const std::string &techniqueName)
{
    // Match the old empty-table diagnostic without loading an FX9 compiler.
    auto name = techniqueName;
    std::transform(name.begin(), name.end(), name.begin(),
                   [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
    core.Trace("Warning: technique (%s) not found!", name.c_str());
    return false;
}

bool Effects::next()
{
    return false;
}

ID3DXEffect *Effects::getEffectPointer(const std::string &)
{
    return nullptr;
}
#endif // _WIN32
