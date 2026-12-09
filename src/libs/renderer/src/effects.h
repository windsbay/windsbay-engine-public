#ifdef _WIN32 // Effects
#pragma once

#include <string>
#include <unordered_map>

struct IDirect3DDevice9;
struct ID3DXEffect;

// Windows deliberately does not compile FX9. These entry points retain
// the legacy callers' miss/no-op behavior without exposing the old SDK.
class Effects final
{
  public:
    Effects(Effects &) = delete;
    Effects(Effects &&) = delete;
    Effects &operator=(Effects &) = delete;
    Effects &operator=(Effects &&) = delete;

    explicit Effects(IDirect3DDevice9 *d3dDevice = nullptr);
    ~Effects();
    // Retained compatibility entry points; no FX9 state is acquired.
    void setDevice(IDirect3DDevice9 *device);
    void compile(const char *fxPath);
    void release();
    bool begin(const std::string &techniqueName);
    bool next();
    ID3DXEffect *getEffectPointer(const std::string &techniqueName);
};
#endif // _WIN32
