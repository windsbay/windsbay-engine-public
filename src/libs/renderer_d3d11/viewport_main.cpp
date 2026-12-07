#include "render_device.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#include <string_view>
#include <vector>

using namespace DirectX;
using namespace windsbay::graphics;

namespace
{
struct DrawItem
{
    XMFLOAT3 position;
    float yaw;
    float scale;
    float fps;
    std::vector<uint32_t> frames;
};

struct Scene
{
    struct Section
    {
        uint32_t first;
        uint32_t count;
        uint32_t texture;
    };
    struct Model
    {
        Mesh mesh;
        std::vector<Section> sections;
        std::vector<XMFLOAT4X4> poses;
        UINT joints;
        UINT poseCount;
    };
    std::vector<Model> meshes;
    std::vector<Microsoft::WRL::ComPtr<ID3D11ShaderResourceView>> textures;
    std::vector<DrawItem> items;
};

template<typename T>
void Read(std::ifstream &input, std::span<T> values)
{
    input.read(reinterpret_cast<char *>(values.data()), static_cast<std::streamsize>(values.size_bytes()));
    if (!input)
        throw std::runtime_error("Truncated scene");
}

template<typename T>
T Read(std::ifstream &input)
{
    T value{};
    Read(input, std::span<T>(&value, 1));
    return value;
}

UINT Count(std::ifstream &input, UINT limit)
{
    const UINT count = Read<uint32_t>(input);
    if (!count || count > limit)
        throw std::runtime_error("Invalid scene count");
    return count;
}

Scene Load(const std::filesystem::path &path, RenderDevice &renderer)
{
    std::ifstream input(path, std::ios::binary);
    if (Read<uint32_t>(input) != 0x33524257)
        throw std::runtime_error("Unexpected scene format");
    Scene scene{};
    const auto meshCount = Count(input, 256);
    const auto objectCount = Count(input, 4096);
    const auto textureCount = Read<uint32_t>(input);
    if (textureCount > 256)
        throw std::runtime_error("Too many scene textures");
    for (UINT index = 0; index < textureCount; ++index)
    {
        const auto width = Count(input, 4096);
        const auto height = Count(input, 4096);
        const auto format = Read<uint32_t>(input);
        if ((width % 4) || (height % 4) || (format != 1 && format != 3))
            throw std::runtime_error("Invalid BC scene texture");
        const auto pitch = width / 4 * (format == 1 ? 8 : 16);
        std::vector<std::byte> bytes(static_cast<size_t>(pitch) * (height / 4));
        Read(input, std::span(bytes));
        scene.textures.push_back(renderer.UploadTexture(
            width, height, format == 1 ? DXGI_FORMAT_BC1_UNORM : DXGI_FORMAT_BC3_UNORM, pitch, bytes.data()));
    }
    for (UINT mesh = 0; mesh < meshCount; ++mesh)
    {
        std::vector<Vertex> vertices(Count(input, 1000000));
        std::vector<uint32_t> indices(Count(input, 3000000));
        std::vector<Scene::Section> sections(Count(input, 65536));
        const auto joints = Read<uint32_t>(input);
        const auto poses = Read<uint32_t>(input);
        if (joints > 128 || poses > 360 || (joints == 0) != (poses == 0))
            throw std::runtime_error("Invalid skin palette dimensions");
        Read(input, std::span(vertices));
        for (const auto &vertex : vertices)
        {
            if (!joints)
                break;
            for (UINT shift = 0; shift < 32; shift += 8)
                if (((vertex.joints >> shift) & 255) >= joints)
                    throw std::runtime_error("Invalid vertex joint");
        }
        Read(input, std::span(indices));
        if (indices.size() % 3 || std::any_of(indices.begin(), indices.end(),
                                             [&](uint32_t index) { return index >= vertices.size(); }))
            throw std::runtime_error("Invalid scene index");
        Read(input, std::span(sections));
        UINT start = 0;
        for (const auto &section : sections)
        {
            if (section.first != start || !section.count || section.count % 3 ||
                section.count > indices.size() - start || section.texture > textureCount)
                throw std::runtime_error("Invalid scene material section");
            start += section.count;
        }
        if (start != indices.size())
            throw std::runtime_error("Incomplete scene material sections");
        std::vector<XMFLOAT4X4> palettes(static_cast<size_t>(joints) * poses);
        if (!palettes.empty())
            Read(input, std::span(palettes));
        scene.meshes.push_back({renderer.Upload(vertices, indices), std::move(sections), std::move(palettes), joints, poses});
    }
    for (UINT object = 0; object < objectCount; ++object)
    {
        DrawItem item{};
        item.position = Read<XMFLOAT3>(input);
        item.yaw = Read<float>(input);
        item.scale = Read<float>(input);
        item.fps = Read<float>(input);
        item.frames.resize(Count(input, 256));
        Read(input, std::span(item.frames));
        if (!std::isfinite(item.position.x) || !std::isfinite(item.position.y) || !std::isfinite(item.position.z) ||
            !std::isfinite(item.yaw) || !std::isfinite(item.scale) || item.scale <= 0 ||
            !std::isfinite(item.fps) || item.fps < 0 || item.fps > 1000 ||
            std::any_of(item.frames.begin(), item.frames.end(), [meshCount](uint32_t frame) { return frame >= meshCount; }))
            throw std::runtime_error("Invalid scene object");
        scene.items.push_back(std::move(item));
    }
    if (input.peek() != std::char_traits<char>::eof())
        throw std::runtime_error("Unexpected trailing scene data");
    return scene;
}

LRESULT CALLBACK WindowProcedure(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    if (message == WM_DESTROY)
    {
        PostQuitMessage(0);
        return 0;
    }
    if (message == WM_KEYDOWN && wparam == VK_ESCAPE)
    {
        DestroyWindow(window);
        return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

void Render(RenderDevice &renderer, const Scene &scene, LONG width, LONG height, double seconds, float yaw)
{
    const auto eye = XMVectorSet(7.5f * std::sin(yaw), 4.2f, -7.5f * std::cos(yaw), 1);
    const auto view = XMMatrixLookAtLH(eye, XMVectorSet(0, 0.9f, 0, 1), XMVectorSet(0, 1, 0, 0));
    const auto projection = XMMatrixPerspectiveFovLH(XM_PIDIV4, static_cast<float>(width) / height, 0.1f, 180);
    renderer.Begin();
    renderer.DrawSky(view, projection);
    for (const auto &item : scene.items)
    {
        const auto world = XMMatrixScaling(item.scale, item.scale, item.scale) *
            XMMatrixRotationY(XMConvertToRadians(item.yaw)) * XMMatrixTranslationFromVector(XMLoadFloat3(&item.position));
        const auto frame = static_cast<size_t>(std::fmod(seconds * item.fps, static_cast<double>(item.frames.size())));
        const auto &model = scene.meshes[item.frames[frame]];
        if (model.poseCount)
        {
            const auto pose = static_cast<size_t>(std::fmod(seconds * 30, static_cast<double>(model.poseCount)));
            renderer.SetSkin(std::span(model.poses).subspan(pose * model.joints, model.joints));
        }
        else
            renderer.SetSkin({});
        for (const auto &section : model.sections)
        {
            auto *texture = section.texture ? scene.textures[section.texture - 1].Get() : nullptr;
            renderer.Draw(model.mesh, section.first, section.count, texture, world, view * projection);
        }
    }
}
}

int wmain(int argc, wchar_t **argv)
{
    try
    {
        if (argc < 2)
            throw std::runtime_error("Usage: windsbay-d3d11-viewer <scene.wbr> [--warp] [--visible-check] [--lighting <preset>] [--check <output prefix> | --check-sky <output prefix> | --check-shadow <output prefix> | --check-contact <output prefix> | --check-water <output prefix> | --check-hud <output prefix> | --check-indices <output prefix> | --check-stream <output prefix>]");
        bool software = false;
        auto lighting = LightingPreset::Legacy;
        std::filesystem::path capture;
        bool visibleCheck = false;
        bool checkSky = false;
        bool checkShadow = false;
        bool checkContact = false;
        bool checkWater = false;
        bool checkHud = false;
        bool checkIndices = false;
        bool checkStream = false;
        for (int i = 2; i < argc; ++i)
        {
            std::wstring_view arg = argv[i];
            if (arg == L"--warp")
                software = true;
            else if (arg == L"--visible-check")
                visibleCheck = true;
            else if (arg == L"--lighting" && i + 1 < argc)
            {
                const std::wstring_view profile = argv[++i];
                if (std::any_of(profile.begin(), profile.end(), [](wchar_t c) { return c > 127; }))
                    throw std::runtime_error("Lighting preset names use ASCII");
                // The ASCII check above makes the narrowing explicit and lossless.
                std::string ascii;
                ascii.reserve(profile.size());
                for (const wchar_t c : profile)
                    ascii.push_back(static_cast<char>(c));
                lighting = ParseLightingPreset(ascii);
            }
            else if ((arg == L"--check" || arg == L"--check-sky" || arg == L"--check-shadow" || arg == L"--check-contact" || arg == L"--check-water" || arg == L"--check-hud" || arg == L"--check-indices" || arg == L"--check-stream") && i + 1 < argc && capture.empty())
            {
                checkSky = arg == L"--check-sky";
                checkShadow = arg == L"--check-shadow";
                checkContact = arg == L"--check-contact";
                checkWater = arg == L"--check-water";
                checkHud = arg == L"--check-hud";
                checkIndices = arg == L"--check-indices";
                checkStream = arg == L"--check-stream";
                capture = argv[++i];
            }
            else
                throw std::runtime_error("Unknown viewer option");
        }

        auto module = GetModuleHandleW(nullptr);
        WNDCLASSW type{};
        type.hInstance = module;
        type.lpfnWndProc = WindowProcedure;
        type.lpszClassName = L"WindsBayD3D11Viewport";
        type.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
        if (!RegisterClassW(&type))
            throw std::runtime_error("RegisterClassW failed");
        auto window = CreateWindowW(type.lpszClassName, L"WindsBay Engine · Direct3D 11", WS_OVERLAPPEDWINDOW,
                                    CW_USEDEFAULT, CW_USEDEFAULT, 960, 640, nullptr, nullptr, module, nullptr);
        if (!window)
            throw std::runtime_error("CreateWindowW failed");
        if (capture.empty() || visibleCheck)
            ShowWindow(window, SW_SHOW);
        RenderDevice renderer(window, software);
        renderer.SetLightingPreset(lighting);
        auto scene = Load(argv[1], renderer);
        const auto skinCount = std::count_if(scene.meshes.begin(), scene.meshes.end(),
                                             [](const auto &model) { return model.joints != 0; });
        std::printf("WB_D3D11 driver=%s feature=0x%x meshes=%zu objects=%zu textures=%zu skins=%td\n",
                    software ? "warp" : "hardware", static_cast<unsigned>(renderer.FeatureLevel()),
                    scene.meshes.size(), scene.items.size(), scene.textures.size(), skinCount);

        if (checkIndices)
        {
            using namespace DirectX;
            renderer.Resize(320, 240);
            renderer.SetLightingPreset(LightingPreset::Day);
            const auto view = XMMatrixLookAtLH(XMVectorSet(0, 7, -6, 1), XMVectorZero(), XMVectorSet(0, 1, 0, 0));
            const auto vp = XMMatrixMultiply(view, XMMatrixOrthographicLH(8, 6, 0.1f, 35));
            const auto world = XMMatrixIdentity();
            const auto vertex = [](float x, float y, float z, uint32_t color) {
                return Vertex{{x, y, z}, {0, 1, 0}, color, {}, 0, {}};
            };
            const Vertex floor[] = {vertex(-4, 0, -4, 0xffc8c8c8), vertex(-4, 0, 4, 0xffc8c8c8),
                                    vertex(4, 0, 4, 0xffc8c8c8), vertex(4, 0, -4, 0xffc8c8c8)};
            const Vertex box[] = {vertex(-1, 1, -1, 0xff4080e0), vertex(-1, 1, 1, 0xff4080e0),
                                  vertex(1, 1, 1, 0xff4080e0), vertex(1, 1, -1, 0xff4080e0)};
            constexpr uint32_t indices32[] = {0, 1, 2, 0, 2, 3};
            constexpr uint16_t indices16[] = {0, 1, 2, 0, 2, 3};
            const auto floor32 = renderer.Upload(floor, indices32);
            const auto box32 = renderer.Upload(box, indices32);
            const auto floor16 = renderer.Upload(floor, indices16);
            const auto box16 = renderer.Upload(box, indices16);
            D3D11_BUFFER_DESC before{}, after{};
            floor32.indices->GetDesc(&before);
            floor16.indices->GetDesc(&after);
            if (floor32.indexFormat != DXGI_FORMAT_R32_UINT || floor16.indexFormat != DXGI_FORMAT_R16_UINT ||
                before.ByteWidth != sizeof(indices32) || after.ByteWidth != sizeof(indices16))
                throw std::runtime_error("Index buffer did not preserve width");
            for (int step = 0; step < 3; ++step)
            {
                const auto &ground = step == 1 ? floor16 : floor32;
                const auto &raised = step == 1 ? box16 : box32;
                renderer.Begin();
                renderer.SetSkin({});
                if (step < 2)
                {
                    if (!renderer.BeginSunShadow({0, 0, 0}, 12) )
                        throw std::runtime_error("Sun shadow pass unavailable for index fixture");
                    renderer.DrawShadow(ground, world);
                    renderer.DrawShadow(raised, world);
                    renderer.EndSunShadow();
                    if (!renderer.BeginContactDepth(vp))
                        throw std::runtime_error("Contact depth pass unavailable for index fixture");
                    renderer.DrawContactDepth(ground, world);
                    renderer.DrawContactDepth(raised, world);
                    renderer.EndContactDepth();
                }
                renderer.Draw(ground, 0, ground.indexCount, nullptr, world, vp);
                renderer.Draw(raised, 0, raised.indexCount, nullptr, world, vp);
                auto file = capture;
                file += L"-" + std::to_wstring(step) + L".ppm";
                renderer.Capture(file);
                renderer.Present();
            }
            DestroyWindow(window);
            std::printf("WB_D3D11_INDEX_PASS before=%u after=%u\n", before.ByteWidth, after.ByteWidth);
            return 0;
        }

        if (checkStream)
        {
            renderer.Resize(320, 240);
            renderer.SetLightingPreset(LightingPreset::Legacy);
            const auto identity = XMMatrixIdentity();
            const auto vertex = [](float x, float y, uint32_t color) {
                return Vertex{{x, y, 0.5f}, {0, 0, 1}, color, {}, 0, {}};
            };
            const Vertex reference[] = {vertex(-0.9f, -0.5f, 0xff0000ff), vertex(-0.5f, 0.5f, 0xff0000ff),
                                        vertex(-0.1f, -0.5f, 0xff0000ff), vertex(0.1f, -0.5f, 0xff00ff00),
                                        vertex(0.5f, 0.5f, 0xff00ff00), vertex(0.9f, -0.5f, 0xff00ff00)};
            constexpr uint16_t triangle[] = {0, 1, 2};
            const auto indices = renderer.UploadIndices(triangle);
            const auto finish = [&](const wchar_t *suffix, const char *name, TransientUploads expected) {
                const auto actual = renderer.FrameTransientUploads();
                if (actual.discards != expected.discards || actual.appends != expected.appends ||
                    actual.allocations != expected.allocations)
                    throw std::runtime_error("Unexpected transient vertex map or allocation count");
                auto file = capture;
                file += suffix;
                renderer.Capture(file);
                renderer.Present(false);
                std::printf("WB_D3D11_STREAM %s discard=%u append=%u allocations=%u\n",
                            name, actual.discards, actual.appends, actual.allocations);
            };
            renderer.Begin();
            renderer.SetSkin({});
            renderer.DrawColoredTriangles(reference, identity, identity);
            finish(L"-reference.ppm", "reference", {1, 0, 1});
            const std::span positions(reference);
            const auto drawLeft = [&]() { renderer.DrawColoredTriangles(positions.first<3>(), identity, identity); };
            const auto drawRight = [&]() {
                renderer.DrawColoredTriangles(positions.last<3>(), identity, identity, &indices);
            };
            renderer.Begin();
            drawLeft();
            drawRight();
            finish(L"-append.ppm", "append", {1, 1, 0});
            const std::vector<Vertex> filler(99, vertex(2, 2, 0xffffffff));
            renderer.Begin();
            drawLeft();
            renderer.DrawColoredTriangles(std::span(filler).first(72), identity, identity);
            drawRight();
            finish(L"-wrap.ppm", "wrap", {3, 0, 0});
            renderer.Begin();
            drawLeft();
            renderer.DrawColoredTriangles(filler, identity, identity);
            drawRight();
            finish(L"-grow.ppm", "grow", {2, 1, 1});
            DestroyWindow(window);
            return 0;
        }

        if (checkHud)
        {
            renderer.Resize(320, 240);
            HudTexture hud;
            for (int step = 0; step < 3; ++step)
            {
                const UINT width = step == 2 ? 80 : 64;
                constexpr UINT height = 48;
                std::vector<uint32_t> pixels(width * height);
                for (UINT y = 0; y < height; ++y)
                    for (UINT x = 0; x < width; ++x)
                        pixels[y * width + x] = y < height / 2
                            ? (step == 0 ? 0xffff2200u : 0x900055ffu)
                            : 0xff33bb22u;
                const auto oldStorage = hud.storage;
                const auto oldView = hud.view;
                renderer.UpdateHudTexture(hud, width, height, pixels.data());
                // Both the texture and its view must be retained for equal dimensions.
                if (step != 0 && ((hud.storage.Get() == oldStorage.Get()) != (step == 1) ||
                                  (hud.view.Get() == oldView.Get()) != (step == 1)))
                    throw std::runtime_error("HUD resource lifetime mismatch");
                const auto reference = renderer.UploadTexture(width, height, DXGI_FORMAT_B8G8R8A8_UNORM,
                                                              width * 4, pixels.data());
                for (const bool candidate : {false, true})
                {
                    renderer.Begin();
                    renderer.SetSkin({});
                    renderer.DrawPanels(candidate ? hud.view.Get() : reference.Get(), width, height, width, height / 2);
                    auto file = capture;
                    file += L"-" + std::to_wstring(step) + (candidate ? L"-reuse.ppm" : L"-reference.ppm");
                    renderer.Capture(file);
                    renderer.Present();
                }
            }
            DestroyWindow(window);
            std::puts("WB_D3D11_HUD_PASS");
            return 0;
        }

        if (checkWater)
        {
            using namespace DirectX;
            renderer.Resize(800, 480);
            const auto view = XMMatrixLookAtLH(XMVectorSet(0, 3.5, -12, 1),
                                             XMVectorSet(0, 0, 5, 1), XMVectorSet(0, 1, 0, 0));
            const auto projection = XMMatrixPerspectiveFovLH(XM_PI / 3.f, 800.f / 480.f, .2f, 60.f);
            const auto world = XMMatrixIdentity();
            const auto vertex = [](float x, float y, float z) {
                return Vertex{{x, y, z}, {0, 1, 0}, 0xff547681, {}, 0, {}};
            };
            for (int mode = 0; mode < 6; ++mode)
            {
                const auto preset = mode == 2 || mode == 5 ? LightingPreset::Overcast :
                                    mode == 3 ? LightingPreset::Legacy : LightingPreset::Day;
                const float surfaceSlope = mode == 1 ? 0.30f : 0.f;
                const Vertex water[] = {vertex(-12,0,-8), vertex(-12,surfaceSlope,28), vertex(12,surfaceSlope,28),
                                        vertex(-12,0,-8), vertex(12,surfaceSlope,28), vertex(12,0,-8)};
                renderer.SetLightingPreset(preset);
                renderer.Begin();
                renderer.SetSkin({});
                if (!renderer.DrawHarborWater(water, world, view, projection, mode >= 4))
                {
                    if (mode != 3)
                        throw std::runtime_error("Water material unavailable");
                    renderer.DrawColoredTriangles(water, world, XMMatrixMultiply(view, projection));
                }
                else if (mode == 3)
                    throw std::runtime_error("Legacy unexpectedly uses water material");
                auto file = capture;
                file += L"-" + std::to_wstring(mode) + L".ppm";
                renderer.Capture(file);
                renderer.Present();
            }
            DestroyWindow(window);
            std::puts("WB_D3D11_WATER_PASS");
            return 0;
        }

        if (checkContact)
        {
            using namespace DirectX;
            const auto view = XMMatrixLookAtLH(XMVectorSet(0, 5, -8, 1), XMVectorZero(), XMVectorSet(0, 1, 0, 0));
            const auto vp = XMMatrixMultiply(view, XMMatrixOrthographicLH(11.f, 6.6f, 0.1f, 40.f));
            const auto identity = XMMatrixIdentity();
            const auto vertex = [](float x, float y, float z, uint32_t color) {
                return Vertex{{x, y, z}, {0, 1, 0}, color, {}, 0, {}};
            };
            const Vertex floor[] = {vertex(-6,0,-6,0xffc8c8c8), vertex(-6,0,6,0xffc8c8c8),
                                    vertex(6,0,6,0xffc8c8c8), vertex(6,0,-6,0xffc8c8c8)};
            constexpr uint32_t boxColor = 0xff245e91;
            const Vertex box[] = {vertex(-.75,0,-.75,boxColor), vertex(-.75,0,.75,boxColor),
                                  vertex(.75,0,.75,boxColor), vertex(.75,0,-.75,boxColor),
                                  vertex(-.75,.45,-.75,boxColor), vertex(-.75,.45,.75,boxColor),
                                  vertex(.75,.45,.75,boxColor), vertex(.75,.45,-.75,boxColor)};
            const uint32_t plane[] = {0,1,2,0,2,3};
            const uint32_t closedBox[] = {0,1,2,0,2,3,4,5,6,4,6,7,0,4,7,0,7,3,
                                          1,5,6,1,6,2,0,4,5,0,5,1,3,7,6,3,6,2};
            const auto floorMesh = renderer.Upload(floor, plane);
            const auto boxMesh = renderer.Upload(box, closedBox);
            renderer.SetLightingPreset(LightingPreset::Day);
            // The sun map is intentionally off. Paired captures keep light and geometry identical.
            for (int size = 0; size < 2; ++size)
            {
                renderer.Resize(size == 0 ? 800 : 500, size == 0 ? 480 : 300);
                for (int mode = 0; mode < 6; ++mode)
                {
                    const bool withBox = mode < 4;
                    const auto placement = XMMatrixTranslation(0, mode >= 2 ? 0.95f : 0.f, 0);
                    renderer.Begin();
                    renderer.SetSkin({});
                    if (mode % 2 == 1)
                    {
                        if (!renderer.BeginContactDepth(vp))
                            throw std::runtime_error("Contact depth unavailable");
                        renderer.DrawContactDepth(floorMesh, identity);
                        if (withBox)
                            renderer.DrawContactDepth(boxMesh, placement);
                        renderer.EndContactDepth();
                    }
                    renderer.Draw(floorMesh, 0, floorMesh.indexCount, nullptr, identity, vp);
                    if (withBox)
                        renderer.Draw(boxMesh, 0, boxMesh.indexCount, nullptr, placement, vp);
                    auto file = capture;
                    file += L"-" + std::to_wstring(size) + L"-" + std::to_wstring(mode) + L".ppm";
                    renderer.Capture(file);
                    renderer.Present();
                }
            }
            DestroyWindow(window);
            std::puts("WB_D3D11_CONTACT_PASS");
            return 0;
        }

        if (checkShadow)
        {
            using namespace DirectX;
            renderer.Resize(800, 480);
            const auto view = XMMatrixLookAtLH(XMVectorSet(0, 9, -6, 1), XMVectorZero(), XMVectorSet(0, 1, 0, 0));
            const auto projection = XMMatrixOrthographicLH(11.f, 6.6f, 0.1f, 40.f);
            const auto vp = XMMatrixMultiply(view, projection);
            const auto world = XMMatrixIdentity();
            const auto vertex = [](float x, float y, float z) {
                return Vertex{{x, y, z}, {0, 1, 0}, 0xffc8c8c8, {}, 0, {}};
            };
            const Vertex floor[] = {vertex(-6,0,-6), vertex(-6,0,6), vertex(6,0,6), vertex(6,0,-6)};
            const Vertex suspended[] = {vertex(-0.75f,1.3f,-0.75f), vertex(-0.75f,1.3f,0.75f),
                                        vertex(0.75f,1.3f,0.75f), vertex(0.75f,1.3f,-0.75f)};
            const uint32_t triangles[] = {0,1,2,0,2,3};
            const auto floorMesh = renderer.Upload(floor, triangles);
            const auto occluder = renderer.Upload(suspended, triangles);
            for (int preset = 0; preset < 2; ++preset)
            {
                renderer.SetLightingPreset(preset == 0 ? LightingPreset::Day : LightingPreset::Dusk);
                for (int mode = 0; mode < 3; ++mode)
                {
                    renderer.Begin();
                    renderer.SetSkin({});
                    if (mode != 0)
                    {
                        if (!renderer.BeginSunShadow({0, 0, 0}, 14.f))
                            throw std::runtime_error("Shadow pass unavailable");
                        renderer.DrawShadow(floorMesh, world);
                        if (mode == 2)
                            renderer.DrawShadow(occluder, world);
                        renderer.EndSunShadow();
                    }
                    // Render the same receiver all three times; only shadow-caster submission varies.
                    renderer.Draw(floorMesh, 0, floorMesh.indexCount, nullptr, world, vp);
                    auto file = capture;
                    file += L"-" + std::to_wstring(preset) + L"-" + std::to_wstring(mode) + L".ppm";
                    renderer.Capture(file);
                    renderer.Present();
                }
            }
            DestroyWindow(window);
            std::puts("WB_D3D11_SHADOW_PASS");
            return 0;
        }

        if (checkSky)
        {
            using namespace DirectX;
            renderer.Resize(800, 480);
            const auto projection = XMMatrixPerspectiveFovLH(XM_PIDIV4, 800.f / 480.f, 0.1f, 180.f);
            const auto towardSun = lighting == LightingPreset::Dusk ? XMVectorSet(0.83f, 0.29f, -0.46f, 0.f)
                                                                   : XMVectorSet(-0.4f, 1.f, -0.5f, 0.f);
            const auto up = XMVectorSet(0.f, 1.f, 0.f, 0.f);
            for (int camera = 0; camera < 3; ++camera)
            {
                const auto eye = camera == 1 ? XMVectorSet(24.f, -6.f, 9.f, 0.f) : XMVectorZero();
                const auto direction = camera == 2 ? XMVector3TransformNormal(towardSun, XMMatrixRotationY(0.35f))
                                                   : towardSun;
                renderer.Begin();
                renderer.DrawSky(XMMatrixLookToLH(eye, direction, up), projection);
                auto file = capture;
                file += L"-" + std::to_wstring(camera) + L".ppm";
                renderer.Capture(file);
                renderer.Present();
            }
            DestroyWindow(window);
            std::puts("WB_D3D11_SKY_PASS");
            return 0;
        }

        if (!capture.empty())
        {
            for (const auto size : {SIZE{800, 480}, SIZE{512, 320}})
            {
                renderer.Resize(size.cx, size.cy);
                for (int pose = 0; pose < 2; ++pose)
                {
                    Render(renderer, scene, size.cx, size.cy, pose * 0.25, 0.65f);
                    auto file = capture;
                    file += L"-" + std::to_wstring(size.cx) + L"-" + std::to_wstring(pose) + L".ppm";
                    renderer.Capture(file);
                    renderer.Present();
                }
            }
            DestroyWindow(window);
            std::puts("WB_D3D11_PASS");
            return 0;
        }

        const auto started = std::chrono::steady_clock::now();
        float yaw = 0.65f;
        while (IsWindow(window))
        {
            MSG message{};
            while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE))
            {
                TranslateMessage(&message);
                DispatchMessageW(&message);
            }
            if (!IsWindow(window))
                break;
            if (IsIconic(window))
            {
                WaitMessage();
                continue;
            }
            RECT area{};
            GetClientRect(window, &area);
            if (area.right > 0 && area.bottom > 0)
            {
                renderer.Resize(area.right, area.bottom);
                yaw += ((GetKeyState(VK_RIGHT) < 0) - (GetKeyState(VK_LEFT) < 0)) * 0.02f;
                const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
                Render(renderer, scene, area.right, area.bottom, seconds, yaw);
                renderer.Present();
            }
        }
        return 0;
    }
    catch (const std::exception &error)
    {
        std::fprintf(stderr, "WB_D3D11_ERROR %s\n", error.what());
        return 1;
    }
}
