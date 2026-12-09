#pragma once

#ifdef _WIN32
#include "geometry_visibility.hpp"
#include "harbor_water_grid.hpp"
#include "render_device.hpp"

#include <map>
#include <tuple>
#include <unordered_map>
#include <vector>

namespace windsbay::graphics
{
// The game renderer submits its existing static geometry and camera to D3D11.
class GameGeometry
{
  public:
    GameGeometry(HWND window, bool software, bool fastContact = false, bool lodContact = false);
    void ConfigureTiming(const std::filesystem::path &path, uint32_t warmupFrames, uint32_t sampleFrames)
    { device_.ConfigureTiming(path, warmupFrames, sampleFrames); }
    void SetLightingPreset(LightingPreset preset, const DirectX::XMFLOAT3 *authoredSun = nullptr,
                           std::string_view authoredPoint = {})
    { device_.SetLightingPreset(preset, authoredSun, authoredPoint); }
    void EnableSunShadows(bool enabled) { shadowsEnabled_ = enabled; }
    size_t ShadowCasterCount() const { return shadowCasterCount_; }
    void EnableContactShadows(bool enabled) { contactEnabled_ = enabled; }
    size_t ContactDepthDrawCount() const { return contactDepthDrawCount_; }
    size_t CameraCulledCount() const { return cameraCulledCount_; }
    void EnableHarborWater(bool enabled, bool authoredShore)
    {
        harborWaterEnabled_ = enabled;
        harborShoreEnabled_ = authoredShore;
    }
    size_t HarborWaterDrawCount() const { return harborWaterDrawCount_; }
    TransientUploads FrameTransientUploads() const { return device_.FrameTransientUploads(); }
    GameGeometry(const GameGeometry &) = delete;
    GameGeometry &operator=(const GameGeometry &) = delete;

    D3D_FEATURE_LEVEL FeatureLevel() const { return device_.FeatureLevel(); }
    void CreateBuffer(bool vertex, int id, size_t size);
    void *MapBuffer(bool vertex, int id);
    void ReleaseBuffer(bool vertex, int id);
    void ForgetTexture(int id);
    void EnableTextureMips(bool enabled) { textureMipsEnabled_ = enabled; }
    bool LoadTexture(int id, const std::filesystem::path &path);
    void BindTexture(int id) { texture_ = id; }
    void SubmitHud(const void *pixels, UINT width, UINT height, UINT panelWidth, UINT panelHeight);
    void Start(uint32_t background);
    void Finish(bool vsync, const std::filesystem::path &capture = {});
    bool Draw(int vertices, uint32_t layoutTag, UINT stride, int indices, int baseVertex, size_t vertexCount,
              size_t start, size_t triangles, const DirectX::XMFLOAT4X4 &world, const DirectX::XMFLOAT4X4 &view,
              const DirectX::XMFLOAT4X4 &projection, bool alphaMask = false);
    size_t DrawCount() const { return draws_; }
    size_t TexturedCount() const { return texturedDraws_; }
    size_t MaskedCount() const { return maskedDraws_; }
    size_t ColoredCount() const { return coloredDraws_; }
    bool HudDrawn() const { return hud_; }
    bool DrawColored(const void *source, UINT stride, size_t triangles,
                     const DirectX::XMFLOAT4X4 &world, const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection);
    bool DrawHarborGrid(const WaterVertex *grid, bool synchronized,
                        const DirectX::XMFLOAT4X4 &world, const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection);

  private:
    void DrawSkyOnce(const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection);
    void DrawWaterVertices(const DirectX::XMFLOAT4X4 &world, const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection,
                           const TriangleIndices16 *indices);
    // Keep resources alive if an animated mesh or texture is remapped before EndFrame.
    struct SceneDraw
    {
        Mesh mesh;
        Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> texture;
        DirectX::XMFLOAT4X4 world;
        DirectX::XMFLOAT4X4 viewProjection;
        bool cameraVisible = true;
        bool alphaMask = false;
    };
    struct BoundedMesh
    {
        Mesh mesh;
        GeometryBounds bounds;
    };
    void FlushSceneDraws();
    std::vector<SceneDraw> sceneDraws_;
    DirectX::XMFLOAT3 shadowCenter_{};
    bool shadowsEnabled_ = false;
    size_t shadowCasterCount_ = 0;
    bool contactEnabled_ = false;
    size_t contactDepthDrawCount_ = 0;
    size_t cameraCulledCount_ = 0;
    bool harborWaterEnabled_ = false;
    bool harborShoreEnabled_ = false;
    size_t harborWaterDrawCount_ = 0;
    using MeshKey = std::tuple<int, int, UINT, uint32_t, int, size_t, size_t, size_t>;

    HWND window_;
    RenderDevice device_;
    bool active_ = false;
    bool skySubmitted_ = false;
    size_t draws_ = 0;
    size_t texturedDraws_ = 0;
    size_t maskedDraws_ = 0;
    size_t coloredDraws_ = 0;
    int texture_ = -1;
    bool textureMipsEnabled_ = false;
    std::unordered_map<int, std::vector<std::byte>> vertices_;
    std::unordered_map<int, std::vector<std::byte>> indices_;
    std::map<MeshKey, BoundedMesh> meshes_;
    std::unordered_map<int, Microsoft::WRL::ComPtr<ID3D11ShaderResourceView>> textures_;
    std::vector<Vertex> coloredVertices_;
    std::array<TriangleIndices16, 2> harborGridIndices_;
    HudTexture hudTexture_;
    UINT panelWidth_ = 0;
    UINT panelHeight_ = 0;
    bool hud_ = false;
};
}
#endif
