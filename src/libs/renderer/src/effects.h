#ifdef _WIN32 // Effects
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

struct IDirect3DDevice9;
struct ID3DXEffect;

class Effects final
{
  private:
    // The opaque entry owns the SDK descriptor only in the implementation.
    // The retired, empty FX9 table needs no new allocation at startup.
    struct Technique;

    IDirect3DDevice9 *device_;

    std::vector<ID3DXEffect *> effects_;
    std::unordered_map<std::string, std::unique_ptr<Technique>> techniques_;

    const Technique *currentTechnique_;
    uint32_t currentPass_;

    std::string_view debugMsg_;

  public:
    Effects(Effects &) = delete;
    Effects(Effects &&) = delete;
    Effects &operator=(Effects &) = delete;
    Effects &operator=(Effects &&) = delete;

    explicit Effects(IDirect3DDevice9 *d3dDevice = nullptr);
    ~Effects();
    // Set device
    void setDevice(IDirect3DDevice9 *device);
    // Compile effect by path
    void compile(const char *fxPath);
    // Release all effects
    void release();
    // Begin technique
    bool begin(const std::string &techniqueName);
    // Execute next technique
    bool next();
    // Get effect pointer by technique name
    ID3DXEffect *getEffectPointer(const std::string &techniqueName);
};
#endif // _WIN32
