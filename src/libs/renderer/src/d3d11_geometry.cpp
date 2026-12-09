#include "d3d11_geometry.hpp"

#include <bit>
#include <spdlog/spdlog.h>

#ifdef _WIN32
#include <algorithm>
#include <array>
#include <cstring>
#include <fstream>
#include <stdexcept>

namespace windsbay::graphics
{
namespace
{
using Microsoft::WRL::ComPtr;

DirectX::XMMATRIX LoadMatrix(const DirectX::XMFLOAT4X4 &matrix)
{
    return DirectX::XMLoadFloat4x4(&matrix);
}

uint32_t ConvertArgb(uint32_t argb)
{
    return (argb & 0xff00ff00) | ((argb & 0xff) << 16) | ((argb >> 16) & 0xff);
}
}

GameGeometry::GameGeometry(HWND window, bool software, bool fastContact, bool lodContact)
    : window_(window), device_(window, software, fastContact, lodContact) {}

void GameGeometry::ReleaseBuffer(bool vertex, int id)
{
    (vertex ? vertices_ : indices_).erase(id);
    std::erase_if(meshes_, [vertex, id](const auto &entry) {
        return (vertex ? std::get<0>(entry.first) : std::get<1>(entry.first)) == id;
    });
}

void GameGeometry::CreateBuffer(bool vertex, int id, size_t size)
{
    ReleaseBuffer(vertex, id);
    (vertex ? vertices_ : indices_).try_emplace(id, size);
}

void *GameGeometry::MapBuffer(bool vertex, int id)
{
    auto &buffers = vertex ? vertices_ : indices_;
    const auto buffer = buffers.find(id);
    if (buffer == buffers.end())
        return nullptr;
    std::erase_if(meshes_, [vertex, id](const auto &entry) {
        return (vertex ? std::get<0>(entry.first) : std::get<1>(entry.first)) == id;
    });
    return buffer->second.data();
}

void GameGeometry::ForgetTexture(int id)
{
    textures_.erase(id);
    if (texture_ == id)
        texture_ = -1;
}

bool GameGeometry::LoadTexture(int id, const std::filesystem::path &path)
{
    std::ifstream input(path, std::ios::binary);
    std::array<uint32_t, 32> header{};
    if (!input.read(reinterpret_cast<char *>(header.data()), sizeof(header)) ||
        header[0] != 0x20534444 || header[1] != 124 || header[19] != 32)
        return false;
    const auto width = header[4];
    const auto height = header[3];
    if (!width || !height || width > 8192 || height > 8192)
        return false;

    DXGI_FORMAT format = DXGI_FORMAT_UNKNOWN;
    UINT pitch = 0;
    UINT rows = 0;
    UINT block = 0;
    if (header[20] & 4)
    {
        block = 16;
        switch (header[21])
        {
        case 0x31545844: format = DXGI_FORMAT_BC1_UNORM; block = 8; break;
        case 0x33545844: format = DXGI_FORMAT_BC2_UNORM; break;
        case 0x35545844: format = DXGI_FORMAT_BC3_UNORM; break;
        default: return false;
        }
        if (width % 4 || height % 4)
            return false;
        pitch = width / 4 * block;
        rows = height / 4;
    }
    else if ((header[20] & 64) && header[22] == 32 && header[23] == 0xff0000 &&
             header[24] == 0x00ff00 && header[25] == 0x0000ff &&
             (header[26] == 0 || header[26] == 0xff000000))
    {
        format = header[26] ? DXGI_FORMAT_B8G8R8A8_UNORM : DXGI_FORMAT_B8G8R8X8_UNORM;
        pitch = width * 4;
        rows = height;
    }
    if (format == DXGI_FORMAT_UNKNOWN || (header[28] & 0x200200u))
        return false;
    // The art profile uses the file's supplied BC mip chain. Legacy
    // configurations keep their old top-level upload byte-for-byte.
    const UINT count = textureMipsEnabled_ && block && (header[2] & 0x20000u)
                           ? std::max(1u, header[7]) : 1u;
    if (count > std::bit_width(std::max(width, height)))
        return false;
    if (count == 1)
    {
        std::vector<std::byte> bytes(static_cast<size_t>(pitch) * rows);
        if (!input.read(reinterpret_cast<char *>(bytes.data()), static_cast<std::streamsize>(bytes.size())))
            return false;
        textures_[id] = device_.UploadTexture(width, height, format, pitch, bytes.data());
        return true;
    }
    std::array<D3D11_SUBRESOURCE_DATA, 14> levels{};
    std::array<size_t, 14> offsets{};
    size_t total = 0;
    for (UINT level = 0; level < count; ++level)
    {
        const UINT w = std::max(1u, width >> level), h = std::max(1u, height >> level);
        levels[level].SysMemPitch = ((w + 3) / 4) * block;
        offsets[level] = total;
        total += static_cast<size_t>(levels[level].SysMemPitch) * ((h + 3) / 4);
    }
    std::vector<std::byte> bytes(total);
    if (!input.read(reinterpret_cast<char *>(bytes.data()), static_cast<std::streamsize>(total)))
        return false;
    for (UINT level = 0; level < count; ++level)
        levels[level].pSysMem = bytes.data() + offsets[level];
    textures_[id] = device_.UploadTextureMips(width, height, format, std::span(levels.data(), count));
    spdlog::info("WB_D3D11_TEXTURE file={} width={} height={} mips={} payload={}",
                 path.filename().string(), width, height, count, total);
    return true;
}

void GameGeometry::Start(uint32_t background)
{
    RECT rect{};
    active_ = !IsIconic(window_) && GetClientRect(window_, &rect) && rect.right > 0 && rect.bottom > 0;
    draws_ = 0;
    skySubmitted_ = false;
    sceneDraws_.clear();
    shadowCasterCount_ = 0;
    contactDepthDrawCount_ = 0;
    cameraCulledCount_ = 0;
    harborWaterDrawCount_ = 0;
    texturedDraws_ = 0;
    maskedDraws_ = 0;
    coloredDraws_ = 0;
    hud_ = false;
    if (!active_)
        return;
    device_.Resize(static_cast<UINT>(rect.right), static_cast<UINT>(rect.bottom));
    device_.Begin(background);
    device_.SetSkin({});
}

void GameGeometry::DrawSkyOnce(const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection)
{
    // WB-RM-1502: wait for the first actual scene submission, after scripts update the camera.
    if (!skySubmitted_)
    {
        device_.DrawSky(LoadMatrix(view), LoadMatrix(projection));
        skySubmitted_ = true;
    }
}

void GameGeometry::SubmitHud(const void *pixels, UINT width, UINT height, UINT panelWidth, UINT panelHeight)
{
    if (pixels)
        device_.UpdateHudTexture(hudTexture_, width, height, pixels);
    panelWidth_ = panelWidth;
    panelHeight_ = panelHeight;
    hud_ = active_ && hudTexture_.view;
}

void GameGeometry::FlushSceneDraws()
{
    using namespace DirectX;
    if (sceneDraws_.empty())
        return;

    if (shadowsEnabled_ && device_.BeginSunShadow(shadowCenter_, 62.f))
    {
        // The depth-only shaders do not sample material alpha. Omit cutout
        // casters rather than draw a false solid shadow through their holes.
        for (const auto &draw : sceneDraws_)
            if (!draw.alphaMask)
            {
                device_.DrawShadow(draw.mesh, XMLoadFloat4x4(&draw.world));
                ++shadowCasterCount_;
            }
        device_.EndSunShadow();
    }
    const auto &contactCamera = sceneDraws_.front().viewProjection;
    if (contactEnabled_ && device_.BeginContactDepth(XMLoadFloat4x4(&contactCamera)))
    {
        // Only opaque geometry from the main camera participates; overlays and water keep their own passes.
        for (const auto &draw : sceneDraws_)
            if (!draw.alphaMask && draw.cameraVisible &&
                std::memcmp(&draw.viewProjection, &contactCamera, sizeof(contactCamera)) == 0)
            {
                device_.DrawContactDepth(draw.mesh, XMLoadFloat4x4(&draw.world));
                ++contactDepthDrawCount_;
            }
        device_.EndContactDepth();
    }
    for (const auto &draw : sceneDraws_)
        if (draw.cameraVisible)
            device_.Draw(draw.mesh, 0, draw.mesh.indexCount, draw.texture.Get(),
                         XMLoadFloat4x4(&draw.world), XMLoadFloat4x4(&draw.viewProjection), draw.alphaMask);
    sceneDraws_.clear();
}

void GameGeometry::Finish(bool vsync, const std::filesystem::path &capture)
{
    if (!active_)
        return;
    FlushSceneDraws();
    if (hud_)
        device_.DrawPanels(hudTexture_.view.Get(), hudTexture_.width, hudTexture_.height, panelWidth_, panelHeight_);
    device_.EndFrameTiming();
    if (!capture.empty())
        device_.Capture(capture);
    device_.Present(vsync);
    active_ = false;
}

bool GameGeometry::Draw(int vertexBuffer, uint32_t layoutTag, UINT stride, int indexBuffer, int baseVertex,
                        size_t vertexCount, size_t start, size_t triangles, const DirectX::XMFLOAT4X4 &world,
                        const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection, bool alphaMask)
{
    // The submitting compatibility adapter has already checked the legacy
    // vertex layout. Keep the opaque layout tag in the existing mesh key.
    constexpr size_t minimumStride = 36;
    if (!active_ || stride < minimumStride || baseVertex < 0 || vertexCount == 0 || triangles == 0)
        return false;

    const MeshKey key{vertexBuffer, indexBuffer, stride, layoutTag, baseVertex, vertexCount, start, triangles};
    auto mesh = meshes_.find(key);
    if (mesh == meshes_.end())
    {
        const auto vertices = vertices_.find(vertexBuffer);
        const auto indices = indices_.find(indexBuffer);
        if (vertices == vertices_.end() || indices == indices_.end())
            return false;
        const auto base = static_cast<size_t>(baseVertex);
        const auto availableVertices = vertices->second.size() / stride;
        const auto availableIndices = indices->second.size() / sizeof(uint16_t);
        if (base > availableVertices || vertexCount > availableVertices - base ||
            start > availableIndices || triangles > (availableIndices - start) / 3)
            return false;

        GeometryBounds bounds;
        std::vector<Vertex> uploadVertices(vertexCount);
        for (size_t i = 0; i < vertexCount; ++i)
        {
            const auto *source = vertices->second.data() + (base + i) * stride;
            auto &vertex = uploadVertices[i];
            std::memcpy(&vertex.position, source, sizeof(vertex.position));
            bounds.Include(vertex.position);
            std::memcpy(&vertex.normal, source + 12, sizeof(vertex.normal));
            uint32_t argb = 0;
            std::memcpy(&argb, source + 24, sizeof(argb));
            vertex.color = ConvertArgb(argb);
            std::memcpy(&vertex.uv, source + 28, sizeof(vertex.uv));
        }
        // WB-RM-1801: legacy sections already have 16-bit indices; avoid widening their GPU buffer.
        std::vector<uint16_t> uploadIndices(triangles * 3);
        for (size_t i = 0; i < uploadIndices.size(); ++i)
        {
            uint16_t index = 0;
            std::memcpy(&index, indices->second.data() + (start + i) * sizeof(index), sizeof(index));
            if (index >= vertexCount)
                return false;
            uploadIndices[i] = index;
        }
        mesh = meshes_.emplace(key, BoundedMesh{device_.Upload(uploadVertices, uploadIndices), bounds}).first;
    }
    const auto texture = textures_.find(texture_);
    auto *material = texture == textures_.end() ? nullptr : texture->second.Get();
    // Never turn a bad masked material into the ordinary opaque white fallback.
    if (alphaMask && !material)
        return false;
    DrawSkyOnce(view, projection);
    using namespace DirectX;
    const auto model = LoadMatrix(world);
    const auto camera = LoadMatrix(view);
    const auto viewProjection = XMMatrixMultiply(camera, LoadMatrix(projection));
    const bool cameraVisible = !mesh->second.bounds.Outside(XMMatrixMultiply(model, viewProjection));
    if (!cameraVisible)
        ++cameraCulledCount_;
    if (shadowsEnabled_ || contactEnabled_)
    {
        // WB-RM-1502: replay opaque lit parts for the selected depth passes and then for camera color.
        // Water already wrote camera depth, so the later opaque pass still correctly resolves occlusion.
        if (sceneDraws_.empty())
        {
            const auto eye = XMMatrixInverse(nullptr, camera);
            XMStoreFloat3(&shadowCenter_, XMVectorMultiplyAdd(eye.r[2], XMVectorReplicate(9.f), eye.r[3]));
        }
        SceneDraw draw{};
        draw.mesh = mesh->second.mesh;
        draw.texture = material;
        XMStoreFloat4x4(&draw.world, model);
        XMStoreFloat4x4(&draw.viewProjection, viewProjection);
        // Objects outside the camera can still cast directional shadows onto visible surfaces.
        draw.cameraVisible = cameraVisible;
        draw.alphaMask = alphaMask;
        sceneDraws_.push_back(std::move(draw));
    }
    else if (cameraVisible)
        device_.Draw(mesh->second.mesh, 0, mesh->second.mesh.indexCount, material, model, viewProjection, alphaMask);
    ++draws_;
    if (alphaMask && cameraVisible)
        ++maskedDraws_;
    if (material)
        ++texturedDraws_;
    return true;
}

bool GameGeometry::DrawColored(const void *source, UINT stride, size_t triangles, const DirectX::XMFLOAT4X4 &world,
                               const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection)
{
    if (!active_ || !source || stride != 16 || triangles == 0 || triangles > 65536)
        return false;
    coloredVertices_.resize(triangles * 3);
    const auto *bytes = static_cast<const std::byte *>(source);
    for (size_t i = 0; i < coloredVertices_.size(); ++i)
    {
        auto &vertex = coloredVertices_[i];
        const auto *input = bytes + i * stride;
        std::memcpy(&vertex.position, input, sizeof(vertex.position));
        uint32_t color = 0;
        std::memcpy(&color, input + 12, sizeof(color));
        vertex.color = ConvertArgb(color);
    }
    DrawWaterVertices(world, view, projection, nullptr);
    return true;
}

bool GameGeometry::DrawHarborGrid(const WaterVertex *grid, bool synchronized, const DirectX::XMFLOAT4X4 &world,
                                  const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection)
{
    if (!active_)
        return false;
    const auto count = synchronized ? surfaceRows * surfaceColumns : waterRows * waterColumns;
    coloredVertices_.resize(count);
    for (size_t i = 0; i < coloredVertices_.size(); ++i)
    {
        coloredVertices_[i].position = {grid[i].x, grid[i].y, grid[i].z};
        coloredVertices_[i].color = ConvertArgb(grid[i].color);
    }
    auto &indices = harborGridIndices_[synchronized];
    if (!indices.buffer)
    {
        indices = device_.UploadIndices(WaterGridIndices(synchronized));
        spdlog::info("WB_D3D11_WATER_GRID vertices={} indices={} stream_bytes={} index_bytes={}",
                     count, indices.count, coloredVertices_.size() * sizeof(Vertex), indices.count * sizeof(uint16_t));
    }
    DrawWaterVertices(world, view, projection, &indices);
    return true;
}

void GameGeometry::DrawWaterVertices(const DirectX::XMFLOAT4X4 &world, const DirectX::XMFLOAT4X4 &view, const DirectX::XMFLOAT4X4 &projection,
                                     const TriangleIndices16 *indices)
{
    DrawSkyOnce(view, projection);
    if (harborWaterEnabled_ && device_.DrawHarborWater(coloredVertices_, LoadMatrix(world), LoadMatrix(view),
                                                     LoadMatrix(projection), harborShoreEnabled_, indices))
        ++harborWaterDrawCount_;
    else
        device_.DrawColoredTriangles(coloredVertices_, LoadMatrix(world),
                                     DirectX::XMMatrixMultiply(LoadMatrix(view), LoadMatrix(projection)), indices);
    ++coloredDraws_;
}
}
#endif
