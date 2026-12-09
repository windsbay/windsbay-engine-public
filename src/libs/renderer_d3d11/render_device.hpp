#pragma once

#include <DirectXMath.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <wrl/client.h>

#include <filesystem>
#include <memory>
#include <cstdint>
#include <span>
#include <string_view>

namespace windsbay::graphics
{
struct Vertex
{
    DirectX::XMFLOAT3 position;
    DirectX::XMFLOAT3 normal;
    uint32_t color;
    DirectX::XMFLOAT2 uv;
    uint32_t joints;
    DirectX::XMFLOAT4 weights;
};

struct Mesh
{
    Microsoft::WRL::ComPtr<ID3D11Buffer> vertices;
    Microsoft::WRL::ComPtr<ID3D11Buffer> indices;
    UINT indexCount = 0;
    DXGI_FORMAT indexFormat = DXGI_FORMAT_R32_UINT;
};

struct HudTexture
{
    Microsoft::WRL::ComPtr<ID3D11Texture2D> storage;
    Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> view;
    UINT width = 0;
    UINT height = 0;
};

struct TriangleIndices16
{
    Microsoft::WRL::ComPtr<ID3D11Buffer> buffer;
    UINT count = 0;
};

struct TransientUploads
{
    unsigned discards = 0;
    unsigned appends = 0;
    unsigned allocations = 0;
};

enum class LightingPreset : uint8_t { Legacy, Day, Dusk, DayLowExposure, Overcast, CoastalDay };
LightingPreset ParseLightingPreset(std::string_view name);
DirectX::XMFLOAT3 ParseSunDirection(std::string_view value);

class RenderDevice
{
  public:
    RenderDevice(HWND window, bool software, bool fastContact = false, bool lodContact = false);
    ~RenderDevice();
    void ConfigureTiming(const std::filesystem::path &logDirectory, uint32_t warmupFrames, uint32_t sampleFrames);
    void EndFrameTiming();
    TransientUploads FrameTransientUploads() const { return transientUploads_; }
    D3D_FEATURE_LEVEL FeatureLevel() const { return featureLevel_; }
    void Resize(UINT width, UINT height);
    Mesh Upload(std::span<const Vertex> vertices, std::span<const uint32_t> indices);
    Mesh Upload(std::span<const Vertex> vertices, std::span<const uint16_t> indices);
    TriangleIndices16 UploadIndices(std::span<const uint16_t> indices);
    Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> UploadTexture(
        UINT width, UINT height, DXGI_FORMAT format, UINT pitch, const void *bytes);
    Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> UploadTextureMips(
        UINT width, UINT height, DXGI_FORMAT format, std::span<const D3D11_SUBRESOURCE_DATA> levels);
    void UpdateHudTexture(HudTexture &hud, UINT width, UINT height, const void *pixels);
    void Begin(uint32_t background = 0xff3d638a);
    void SetLightingPreset(LightingPreset preset, const DirectX::XMFLOAT3 *authoredSun = nullptr);
    void DrawSky(const DirectX::XMMATRIX &view, const DirectX::XMMATRIX &projection);
    bool BeginSunShadow(const DirectX::XMFLOAT3 &center, float span);
    void DrawShadow(const Mesh &mesh, const DirectX::XMMATRIX &world);
    void EndSunShadow();
    bool BeginContactDepth(const DirectX::XMMATRIX &viewProjection);
    void DrawContactDepth(const Mesh &mesh, const DirectX::XMMATRIX &world);
    void EndContactDepth();
    void SetSkin(std::span<const DirectX::XMFLOAT4X4> joints);
    uint64_t SkinUploadCount() const { return skinUploadCount_; }
    void Draw(const Mesh &mesh, UINT offset, UINT count, ID3D11ShaderResourceView *texture,
              const DirectX::XMMATRIX &world, const DirectX::XMMATRIX &viewProjection);
    void DrawColoredTriangles(std::span<const Vertex> vertices, const DirectX::XMMATRIX &world,
                              const DirectX::XMMATRIX &viewProjection, const TriangleIndices16 *indices = nullptr);
    bool DrawHarborWater(std::span<const Vertex> vertices, const DirectX::XMMATRIX &world,
                         const DirectX::XMMATRIX &view, const DirectX::XMMATRIX &projection,
                         bool authoredShore = false, const TriangleIndices16 *indices = nullptr);
    void DrawPanels(ID3D11ShaderResourceView *texture, UINT textureWidth, UINT textureHeight,
                    UINT panelWidth, UINT panelHeight);
    void Capture(const std::filesystem::path &path);
    void Present(bool vsync = true);

  private:
    void CreateTargets();
    void CreateShadowResources();
    void BindDepthPipeline();
    void RestoreColorPipeline();
    void DrawDepth(const Mesh &mesh, const DirectX::XMMATRIX &world, const DirectX::XMFLOAT4X4 &viewProjection);
    void BindIndexedMesh(const Mesh &mesh);
    void BindDraw(const DirectX::XMMATRIX &world, const DirectX::XMMATRIX &viewProjection,
                  ID3D11ShaderResourceView *texture, bool unlit, const DirectX::XMFLOAT3 *waterEye = nullptr, bool authoredShore = false);
    void DrawTransient(std::span<const Vertex> vertices, const TriangleIndices16 *indices = nullptr);

    Microsoft::WRL::ComPtr<ID3D11Device> device_;
    Microsoft::WRL::ComPtr<ID3D11DeviceContext> context_;
    class FrameTiming;
    std::unique_ptr<FrameTiming> timing_;
    Microsoft::WRL::ComPtr<IDXGISwapChain1> swapChain_;
    Microsoft::WRL::ComPtr<ID3D11RenderTargetView> color_;
    Microsoft::WRL::ComPtr<ID3D11DepthStencilView> depth_;
    Microsoft::WRL::ComPtr<ID3D11VertexShader> vertex_;
    Microsoft::WRL::ComPtr<ID3D11PixelShader> pixel_;
    Microsoft::WRL::ComPtr<ID3D11VertexShader> skyVertex_;
    Microsoft::WRL::ComPtr<ID3D11PixelShader> skyPixel_;
    Microsoft::WRL::ComPtr<ID3D11DepthStencilView> shadowDepth_;
    Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> shadowView_;
    Microsoft::WRL::ComPtr<ID3D11SamplerState> shadowSampler_;
    Microsoft::WRL::ComPtr<ID3D11Buffer> shadowConstants_;
    DirectX::XMFLOAT4X4 lightViewProjection_;
    DirectX::XMFLOAT3 sunDirection_{0.f, 1.f, 0.f};
    bool shadowPass_ = false;
    bool shadowReady_ = false;
    Microsoft::WRL::ComPtr<ID3D11DepthStencilView> contactDepth_;
    Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> contactView_;
    Microsoft::WRL::ComPtr<ID3D11Buffer> contactConstants_;
    DirectX::XMFLOAT4X4 contactViewProjection_;
    bool contactPass_ = false;
    bool contactReady_ = false;
    Microsoft::WRL::ComPtr<ID3D11InputLayout> layout_;
    Microsoft::WRL::ComPtr<ID3D11InputLayout> depthLayout_;
    Microsoft::WRL::ComPtr<ID3D11VertexShader> depthVertex_;
    Microsoft::WRL::ComPtr<ID3D11Buffer> constants_;
    Microsoft::WRL::ComPtr<ID3D11Buffer> skin_;
    bool skinDisabledUploaded_ = false;
    uint64_t skinUploadCount_ = 0;
    Microsoft::WRL::ComPtr<ID3D11Buffer> lighting_;
    Microsoft::WRL::ComPtr<ID3D11Buffer> skyTransform_;
    bool skyEnabled_ = false;
    Microsoft::WRL::ComPtr<ID3D11Buffer> transient_;
    UINT transientCapacity_ = 0;
    UINT transientUsed_ = 0;
    TransientUploads transientUploads_;
    Microsoft::WRL::ComPtr<ID3D11RasterizerState> raster_;
    Microsoft::WRL::ComPtr<ID3D11SamplerState> sampler_;
    Microsoft::WRL::ComPtr<ID3D11BlendState> overlayBlend_;
    Microsoft::WRL::ComPtr<ID3D11DepthStencilState> overlayDepth_;
    Microsoft::WRL::ComPtr<ID3D11ShaderResourceView> white_;
    D3D_FEATURE_LEVEL featureLevel_ = {};
    UINT width_ = 0;
    UINT height_ = 0;
};
}
