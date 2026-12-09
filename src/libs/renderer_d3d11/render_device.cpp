#include "render_device.hpp"
#include "frame_present_timing.hpp"

#include <d3dcompiler.h>

#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <charconv>
#include <iomanip>
#include <locale>
#include <system_error>
#include <sstream>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

using DirectX::XMStoreFloat4x4;
using Microsoft::WRL::ComPtr;

namespace windsbay::graphics
{
namespace
{
void Check(HRESULT result, const char *operation)
{
    if (FAILED(result))
    {
        char detail[24]{};
        std::snprintf(detail, sizeof(detail), " (0x%08lx)", static_cast<unsigned long>(result));
        throw std::runtime_error(std::string(operation) + detail);
    }
}

constexpr char Shader[] = R"(
cbuffer DrawData : register(b0) {
    row_major float4x4 world;
    row_major float4x4 viewProjection;
    uint unlit;
    uint contactEnabled;
    uint waterSurface;
    uint waterShore;
    float4 waterEye;
    uint alphaMask;
    uint3 alphaMaskPadding;
};
cbuffer SkinData : register(b1) {
    row_major float4x4 bones[128];
    uint skinning;
};
cbuffer FrameLight : register(b2) {
    float3 sunDirection;
    uint sceneLighting;
    float3 sunRadiance;
    float exposureScale;
    float4 skyIrradiance;
    float4 groundIrradiance;
    float4 pointPositionRadius; // W=0 is the unchanged disabled path.
    float4 pointColorIntensity; // Author values are linear RGB and bounded intensity.
};
cbuffer SkyTransform : register(b3) {
    row_major float4x4 inverseSkyViewProjection;
};
cbuffer ShadowData : register(b4) {
    row_major float4x4 lightViewProjection;
    uint shadowEnabled;
    float shadowTexel;
    float depthBias;
    float shadowPadding;
};
cbuffer ContactData : register(b5) {
    row_major float4x4 inverseContactViewProjection;
    float2 contactSize;
    float2 contactPadding;
};
struct VertexOut {
    float4 position : SV_Position;
    float4 color : COLOR0;
    float3 normal : NORMAL0;
    float2 uv : TEXCOORD0;
    float3 worldPoint : TEXCOORD1;
};
Texture2D<float> shadowDepth : register(t1);
Texture2D<float> contactDepth : register(t2);
SamplerComparisonState shadowCompare : register(s1);
Texture2D baseColor : register(t0);
SamplerState baseSampler : register(s0);
VertexOut vs(float3 position : POSITION, float3 normal : NORMAL, float4 color : COLOR, float2 uv : TEXCOORD0,
             uint4 joints : BLENDINDICES, float4 weights : BLENDWEIGHT) {
    VertexOut output;
    if (skinning != 0) {
        float4x4 skin = bones[joints.x] * weights.x + bones[joints.y] * weights.y +
                        bones[joints.z] * weights.z + bones[joints.w] * weights.w;
        position = mul(float4(position, 1), skin).xyz;
        normal = mul(float4(normal, 0), skin).xyz;
        position.z = -position.z;
        normal.z = -normal.z;
    }
    const float4 worldPosition = mul(float4(position, 1), world);
    output.position = mul(worldPosition, viewProjection);
    output.worldPoint = worldPosition.xyz;
    output.normal = mul(float4(normal, 0), world).xyz;
    output.color = color;
    output.uv = uv;
    return output;
}
float4 depthVS(float3 position : POSITION, uint4 joints : BLENDINDICES, float4 weights : BLENDWEIGHT) : SV_Position {
    // Match the color pass's position math; depth needs no normals, UVs or color outputs.
    if (skinning != 0) {
        float4x4 skin = bones[joints.x] * weights.x + bones[joints.y] * weights.y +
                        bones[joints.z] * weights.z + bones[joints.w] * weights.w;
        position = mul(float4(position, 1), skin).xyz;
        position.z = -position.z;
    }
    const float4 worldPosition = mul(float4(position, 1), world);
    return mul(worldPosition, viewProjection);
}
float3 decodeSRGB(float3 rgb) {
    return lerp(rgb / 12.92, pow((rgb + 0.055) / 1.055, 2.4), step(0.04045, rgb));
}
float3 encodeSRGB(float3 rgb) {
    return lerp(rgb * 12.92, 1.055 * pow(rgb, 1.0 / 2.4) - 0.055, step(0.0031308, rgb));
}
struct SkyVertex {
    float4 position : SV_Position;
    float2 ndc : TEXCOORD0;
};
SkyVertex skyVS(uint index : SV_VertexID) {
    SkyVertex vertex;
    vertex.ndc = index == 0 ? float2(-1, -1) : index == 1 ? float2(-1, 3) : float2(3, -1);
    vertex.position = float4(vertex.ndc, 1, 1);
    return vertex;
}
float3 SkyRadiance(float3 ray, float diskStrength) {
    const float height = saturate(ray.y);
    const float facing = saturate(dot(ray, sunDirection));
    const float dusk = 1 - saturate((sunDirection.y - 0.30) / 0.48);
    const float3 horizon = lerp(float3(0.45, 0.64, 0.87), float3(0.66, 0.22, 0.13), dusk);
    const float3 zenith = lerp(float3(0.075, 0.27, 0.70), float3(0.046, 0.075, 0.23), dusk);
    const float3 ground = horizon * 0.37;
    float3 sky = ray.y >= 0 ? lerp(horizon, zenith, pow(height, 0.42)) :
        lerp(horizon, ground, saturate(-ray.y * 6));
    const float cloud = skyIrradiance.w;
    const float3 cloudHorizon = float3(0.53, 0.56, 0.60);
    const float3 cloudZenith = float3(0.34, 0.40, 0.47);
    sky = lerp(sky, lerp(cloudHorizon, cloudZenith, height), cloud);
    const float sunDisk = smoothstep(0.99992, 0.999975, facing) * smoothstep(0, 0.03, ray.y);
    sky += sunRadiance * (0.32 * pow(facing, 28) + 35 * sunDisk * diskStrength * (1.0 - cloud));
    return sky;
}
float4 skyPS(SkyVertex input) : SV_Target {
    const float3 ray = normalize(mul(float4(input.ndc, 1, 1), inverseSkyViewProjection).xyz);
    float3 sky = SkyRadiance(ray, 1.0) * exposureScale;
    return float4(encodeSRGB(sky / (1.0 + sky)), 1.0);
}
float SunVisibility(float3 surface, float3 n) {
    if (shadowEnabled == 0)
        return 1.0;
    const float4 light = mul(float4(surface + n * 0.012, 1), lightViewProjection);
    const float2 uv = light.xy * float2(0.5, -0.5) + 0.5;
    // Predict the receiver's depth at each shadow texel; a constant bias alone leaves grazing-light acne.
    const float3 dx = ddx(float3(uv, light.z));
    const float3 dy = ddy(float3(uv, light.z));
    const float determinant = dx.x * dy.y - dx.y * dy.x;
    const float2 planeSlope = abs(determinant) > 1e-12 ?
        float2(dx.z * dy.y - dx.y * dy.z, dx.x * dy.z - dx.z * dy.x) / determinant : float2(0, 0);
    if (any(uv <= 0.0) || any(uv >= 1.0) || light.z <= 0.0 || light.z >= 1.0)
        return 1.0;
    float visibility = 0.0;
    const float2 texel = floor(uv / shadowTexel) + 0.5;
    [unroll] for (int x = -1; x <= 1; ++x)
        [unroll] for (int y = -1; y <= 1; ++y) {
            const float2 tap = (texel + float2(x, y)) * shadowTexel;
            const float depth = light.z + dot(planeSlope, tap - uv) - depthBias;
            visibility += shadowDepth.SampleCmpLevelZero(shadowCompare, tap, depth);
        }
    return visibility / 9.0;
}
#ifdef WB_CONTACT_LOD
float ContactTap(float4 clip, float3 surface, float3 n)
{
    if (clip.w <= 0.0)
        return 0.0;
    const float2 uv = clip.xy / clip.w * float2(0.5,-0.5) + 0.5;
    if (any(uv < 0.0) || any(uv >= 1.0))
        return 0.0;
    const int2 pixel = int2(uv * contactSize);
    const float depth = contactDepth.Load(int3(pixel, 0));
    if (depth >= 1.0)
        return 0.0;
    const float2 ndc = ((float2(pixel) + 0.5) / contactSize - 0.5) * float2(2,-2);
    const float4 world = mul(float4(ndc, depth, 1), inverseContactViewProjection);
    const float3 delta = world.xyz / world.w - surface;
    return smoothstep(0.025, 0.11, dot(n, delta)) * (1.0 - smoothstep(0.27, 0.62, length(delta)));
}
#endif
float ContactVisibility(float3 surface, float3 n) {
    // WB-RM-1502: bounded ambient occlusion, independent of the sun map.
    // Reconstruct sampled positions in world units so distant geometry cannot cast a halo.
    const float3 basis = abs(n.y) < 0.9 ? float3(0, 1, 0) : float3(1, 0, 0);
    const float3 tangent = normalize(cross(basis, n));
    const float3 bitangent = cross(n, tangent);
    const float2 disk[8] = {
        float2(0,1), float2(0,-1), float2(1,0), float2(-1,0),
        float2(.707,.707), float2(-.707,.707), float2(.707,-.707), float2(-.707,-.707)
    };
#if defined(WB_CONTACT_FAST) || defined(WB_CONTACT_LOD)
    // WB-RM-1801: projection is linear before perspective divide. Project
    // the disk basis once per receiver, preserving all eight taps and their radii.
    const float4 centerClip = mul(float4(surface + n * 0.10, 1), viewProjection);
    const float4 tangentClip = mul(float4(tangent * 0.34, 0), viewProjection);
    const float4 bitangentClip = mul(float4(bitangent * 0.34, 0), viewProjection);
#endif
#ifdef WB_CONTACT_LOD
    // Perspective clip.w is forward view depth. Keep the eight original
    // offsets nearby and blend to four instead of popping at a distance.
    const float blend = smoothstep(6.0, 10.0, centerClip.w);
    float crossTaps = 0.0;
    [unroll] for (int i = 0; i < 4; ++i)
        crossTaps += ContactTap(centerClip + disk[i].x * tangentClip + disk[i].y * bitangentClip, surface, n);
    float occlusion = crossTaps * 2.0;
    [branch] if (blend < 1.0) {
        float diagonalTaps = 0.0;
        [unroll] for (int i = 4; i < 8; ++i)
            diagonalTaps += ContactTap(centerClip + disk[i].x * tangentClip + disk[i].y * bitangentClip, surface, n);
        occlusion = lerp(crossTaps + diagonalTaps, occlusion, blend);
    }
#else
    float occlusion = 0;
    [unroll] for (int i = 0; i < 8; ++i) {
#ifdef WB_CONTACT_FAST
        const float4 clip = centerClip + disk[i].x * tangentClip + disk[i].y * bitangentClip;
#else
        const float3 samplePoint = surface + (disk[i].x * tangent + disk[i].y * bitangent) * 0.34 + n * 0.10;
        const float4 clip = mul(float4(samplePoint, 1), viewProjection);
#endif
        if (clip.w <= 0.0)
            continue;
        const float2 uv = clip.xy / clip.w * float2(0.5,-0.5) + 0.5;
        if (any(uv < 0.0) || any(uv >= 1.0))
            continue;
        const int2 pixel = int2(uv * contactSize);
        const float depth = contactDepth.Load(int3(pixel, 0));
        if (depth >= 1.0)
            continue;
        const float2 ndc = ((float2(pixel) + 0.5) / contactSize - 0.5) * float2(2,-2);
        const float4 reconstructed = mul(float4(ndc, depth, 1), inverseContactViewProjection);
        const float3 delta = reconstructed.xyz / reconstructed.w - surface;
        const float elevation = dot(n, delta);
        occlusion += smoothstep(0.025, 0.11, elevation) * (1.0 - smoothstep(0.27, 0.62, length(delta)));
    }
#endif
    return 1.0 - min(0.30, occlusion * 0.10);
}
float RectShoreDistance(float2 p, float2 lo, float2 hi) {
    const float2 d = max(lo - p, p - hi);
    return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0);
}
float QuayShoreDistance(float2 position) {
    // WB-RM-1503: authored waterline of wb_port from Sea-0.5.0 generate_harbor.py.
    // The stone quay and two breakwaters intersect all test wave heights; omit their dry decorations.
    const float quay = RectShoreDistance(position, float2(-3.2, -2.95), float2(3.2, 10.0));
    const float west = RectShoreDistance(position, float2(-7.62, -12.0), float2(-6.38, 5.94));
    const float east = RectShoreDistance(position, float2(5.38, -12.0), float2(6.62, 5.94));
    return min(quay, min(west, east));
}
float4 HarborWater(VertexOut input) {
    // WB-RM-1503: shading reacts to submitted wave slopes, with no second displacement.
    // Sky reflection is procedural; it does not reflect scene geometry.
    float3 n = cross(ddx(input.worldPoint), ddy(input.worldPoint));
    n = (n.y < 0 ? -n : n) * rsqrt(max(dot(n, n), 1e-14));
    const bool coastalLook = groundIrradiance.w > 0.5;
    float waveDetail = 0.0;
    if (coastalLook) {
        // WB-RM-1702: fine bands affect the reflected light only. The port
        // heightfield, shore distance and vessel contact remain unmodified.
        const float2 a = float2(0.72, 0.69);
        const float2 b = float2(-0.95, 0.31);
        const float phaseA = dot(input.worldPoint.xz, a) * 8.0 + input.worldPoint.y * 1.8;
        const float phaseB = dot(input.worldPoint.xz, b) * 13.0 - input.worldPoint.y * 2.4;
        const float footprintFade = 1.0 - smoothstep(0.65, 2.35, max(fwidth(phaseA), fwidth(phaseB)));
        const float distanceFade = 1.0 - smoothstep(12.0, 40.0, distance(waterEye.xyz, input.worldPoint));
        const float fade = footprintFade * distanceFade;
        const float2 slope = fade * (a * (0.058 * cos(phaseA)) + b * (0.025 * cos(phaseB)));
        n = normalize(n + float3(-slope.x, 0.0, -slope.y));
        waveDetail = fade * (0.60 * sin(phaseA) + 0.40 * sin(phaseB));
    }
    const float3 toEye = normalize(waterEye.xyz - input.worldPoint);
    const float3 reflected = reflect(-toEye, n);
    const float fresnel = 0.025 + 0.975 * pow(1.0 - saturate(dot(toEye, n)), 5.0);
    const float3 sky = SkyRadiance(reflected, 0.0);
    float3 body = float3(0.017, 0.115, 0.146) * (0.82 + 0.18 * saturate(input.worldPoint.y + 0.5));
    if (coastalLook)
        body *= 1.0 + 0.11 * waveDetail;
    float foam = 0.0;
    if (waterShore != 0) {
        const float2 xz = input.worldPoint.xz;
        const float distanceFromStone = QuayShoreDistance(xz);
        const float wetSide = step(0.0, distanceFromStone);
        const float shallows = (1.0 - smoothstep(0.12, 1.65, distanceFromStone)) * wetSide;
        const float foamPattern = 0.50 + 0.25 * sin(dot(xz, float2(4.1, 2.3))) +
                                     0.25 * sin(dot(xz, float2(-2.7, 7.4)));
        const float surge = clamp(0.20 + input.worldPoint.y * 0.55, 0.07, 0.39);
        const float ripple = 1.0 - smoothstep(0.035, 0.19, abs(distanceFromStone - surge));
        foam = wetSide * ripple * (0.25 + 0.65 * smoothstep(0.18, 0.84, foamPattern));
        body = lerp(body, float3(0.050, 0.22, 0.18), shallows * 0.65);
    }
    const float glint = pow(saturate(dot(reflected, sunDirection)), 80) * saturate(reflected.y * 10);
    float3 rgb = lerp(body, sky, fresnel) + sunRadiance * glint * 0.27;
    if (coastalLook)
        rgb += sunRadiance * (0.055 * pow(saturate(dot(reflected, sunDirection)), 23))
               * saturate(reflected.y * 10);
    rgb = lerp(rgb, float3(0.77, 0.86, 0.84) * (0.7 + 0.3 * skyIrradiance.rgb), foam * 0.78);
    rgb *= exposureScale;
    return float4(encodeSRGB(rgb / (1.0 + rgb)), 1.0);
}
float4 ps(VertexOut input) : SV_Target {
    if (waterSurface != 0)
        return HarborWater(input);
    float4 sampled = baseColor.Sample(baseSampler, input.uv);
    // Stock cutout: the tested texel writes neither color nor camera depth.
    // Keep ordinary opaque material shading and blending unchanged.
    if (alphaMask != 0)
        clip(sampled.a - 0.5);
    if (unlit != 0)
        return input.color * sampled;
    if (sceneLighting != 0) {
        float3 n = input.normal * rsqrt(max(dot(input.normal, input.normal), 1e-8));
        float3 irradiance = lerp(groundIrradiance.rgb, skyIrradiance.rgb, saturate(n.y * 0.5 + 0.5));
        if (contactEnabled != 0 && dot(input.normal, input.normal) > 1e-8)
            irradiance *= ContactVisibility(input.worldPoint, n);
        const float facing = saturate(dot(n, sunDirection));
        irradiance += sunRadiance * facing * SunVisibility(input.worldPoint, n);
        [branch] if (pointPositionRadius.w > 0) {
            const float3 towardLamp = pointPositionRadius.xyz - input.worldPoint;
            const float distance2 = dot(towardLamp, towardLamp);
            const float radius2 = pointPositionRadius.w * pointPositionRadius.w;
            const float soften = saturate(1.0 - distance2 / radius2);
            const float lambert = saturate(dot(n, towardLamp * rsqrt(max(distance2, 1e-8))));
            // Smooth finite influence. No local shadow term is invented.
            irradiance += pointColorIntensity.rgb * (pointColorIntensity.w * lambert * soften * soften);
        }
        float3 rgb = decodeSRGB(input.color.rgb) * decodeSRGB(sampled.rgb) * irradiance * exposureScale;
        // WB-RM-1502: first material-lighting slice; tone map lit surfaces only. HUD is unchanged.
        return float4(encodeSRGB(rgb / (1.0 + rgb)), input.color.a * sampled.a);
    }
    float light = 0.55 + 0.45 * saturate(dot(normalize(input.normal), normalize(float3(-0.4, 1, -0.5))));
    return float4(input.color.rgb * sampled.rgb * light, input.color.a * sampled.a);
}
)";

struct Constants
{
    DirectX::XMFLOAT4X4 world;
    DirectX::XMFLOAT4X4 viewProjection;
    uint32_t unlit;
    uint32_t contactEnabled;
    uint32_t waterSurface;
    uint32_t waterShore;
    DirectX::XMFLOAT4 waterEye;
    uint32_t alphaMask;
    uint32_t alphaMaskPadding[3];
};
static_assert(sizeof(Constants) == 176);
struct ContactConstants
{
    DirectX::XMFLOAT4X4 inverseViewProjection;
    DirectX::XMFLOAT2 size;
    DirectX::XMFLOAT2 padding;
};
static_assert(sizeof(ContactConstants) == 80);

struct LightConstants
{
    DirectX::XMFLOAT3 sunDirection;
    uint32_t enabled;
    DirectX::XMFLOAT3 sunRadiance;
    float exposureScale;
    DirectX::XMFLOAT4 skyIrradiance;
    DirectX::XMFLOAT4 groundIrradiance;
    DirectX::XMFLOAT4 pointPositionRadius;
    DirectX::XMFLOAT4 pointColorIntensity;
};
static_assert(sizeof(LightConstants) == 96);
constexpr UINT ShadowResolution = 1024;
struct ShadowConstants
{
    DirectX::XMFLOAT4X4 viewProjection;
    uint32_t enabled;
    float texel;
    float bias;
    float padding;
};
static_assert(sizeof(ShadowConstants) == 80);

struct SkinConstants
{
    DirectX::XMFLOAT4X4 bones[128];
    uint32_t enabled;
    uint32_t padding[3];
};

ComPtr<ID3DBlob> Compile(const char *entry, const char *target, const D3D_SHADER_MACRO *defines = nullptr)
{
    ComPtr<ID3DBlob> code, diagnostics;
    HRESULT result = D3DCompile(Shader, sizeof(Shader) - 1, nullptr, defines, nullptr, entry, target,
                                D3DCOMPILE_ENABLE_STRICTNESS, 0, &code, &diagnostics);
    if (FAILED(result) && diagnostics)
        throw std::runtime_error(std::string(static_cast<const char *>(diagnostics->GetBufferPointer()),
                                             diagnostics->GetBufferSize()));
    Check(result, "D3DCompile");
    return code;
}

template<typename T>
ComPtr<ID3D11Buffer> Immutable(ID3D11Device *device, std::span<const T> data, UINT binding)
{
    if (data.empty() || data.size_bytes() > std::numeric_limits<UINT>::max())
        throw std::invalid_argument("Invalid GPU buffer size");
    D3D11_BUFFER_DESC desc{};
    desc.ByteWidth = static_cast<UINT>(data.size_bytes());
    desc.Usage = D3D11_USAGE_IMMUTABLE;
    desc.BindFlags = binding;
    D3D11_SUBRESOURCE_DATA source{};
    source.pSysMem = data.data();
    ComPtr<ID3D11Buffer> buffer;
    Check(device->CreateBuffer(&desc, &source, &buffer), "CreateBuffer");
    return buffer;
}
}

// WB-RM-1504: nonblocking GPU queries bracket rendering, not Present, readback or game logic.
// WB-RM-1803: a separate CPU clock around Present shows time spent inside the driver's submission call.
class RenderDevice::FrameTiming
{
    using Clock = std::chrono::steady_clock;
    struct Slot
    {
        ComPtr<ID3D11Query> disjoint, first, last;
        Clock::time_point start;
        double cpuMs = 0.0;
        double presentCpuMs = -1.0; // No matching Present yet.
        uint32_t frame = 0;
    };
    struct Sample { uint32_t frame; double cpuMs; double gpuMs; double presentCpuMs; };
    static constexpr size_t SlotCount = 32;
    std::array<Slot, SlotCount> slots_;
    std::vector<Sample> samples_;
    ID3D11DeviceContext &context_;
    std::filesystem::path path_;
    uint32_t warmup_, requested_, frame_ = 0, submitted_ = 0, busy_ = 0, rejected_ = 0;
    size_t read_ = 0, pending_ = 0;
    Slot *active_ = nullptr;
    bool finished_ = false;

    void Collect()
    {
        while (pending_)
        {
            const auto &slot = slots_[read_];
            D3D11_QUERY_DATA_TIMESTAMP_DISJOINT timing{};
            UINT64 first = 0, last = 0;
            constexpr auto flags = D3D11_ASYNC_GETDATA_DONOTFLUSH;
            const auto result = context_.GetData(slot.disjoint.Get(), &timing, sizeof(timing), flags);
            if (result == S_FALSE)
                break;
            if (FAILED(result))
            {
                Finish("read_error");
                break;
            }
            const auto a = context_.GetData(slot.first.Get(), &first, sizeof(first), flags);
            const auto b = context_.GetData(slot.last.Get(), &last, sizeof(last), flags);
            if (FAILED(a) || FAILED(b))
            {
                Finish("read_error");
                break;
            }
            if (a != S_OK || b != S_OK)
                break;
            if (timing.Disjoint || timing.Frequency == 0 || last <= first)
                ++rejected_;
            else
                samples_.push_back({slot.frame, slot.cpuMs, 1000.0 * double(last - first) / double(timing.Frequency), slot.presentCpuMs});
            read_ = (read_ + 1) % SlotCount;
            --pending_;
        }
    }

    void Publish(std::string_view status) const
    {
        // Per-profile CSV files are unique. Publish a complete file atomically without replacing one.
        std::ostringstream csv;
        csv.imbue(std::locale::classic());
        csv << "frame,cpu_scope_ms,gpu_render_ms,present_cpu_ms\n" << std::setprecision(10);
        for (const auto &sample : samples_)
        {
            csv << sample.frame << ',' << sample.cpuMs << ',' << sample.gpuMs << ',';
            if (sample.presentCpuMs >= 0.0)
                csv << sample.presentCpuMs;
            csv << '\n';
        }
        const auto bytes = csv.view();
        std::filesystem::path stage;
        HANDLE file = INVALID_HANDLE_VALUE;
        for (unsigned suffix = 0; suffix < 128; ++suffix)
        {
            stage = path_ / (L"d3d11-frame-timing-" + std::to_wstring(suffix) + L".tmp");
            file = CreateFileW(stage.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
            if (file != INVALID_HANDLE_VALUE)
                break;
            if (GetLastError() != ERROR_FILE_EXISTS)
                break;
        }
        bool published = false;
        if (file != INVALID_HANDLE_VALUE)
        {
            DWORD written = 0;
            const auto size = static_cast<DWORD>(bytes.size());
            const bool flushed = WriteFile(file, bytes.data(), size, &written, nullptr) &&
                                 written == size && FlushFileBuffers(file);
            const bool closed = CloseHandle(file) != 0;
            if (flushed && closed)
                for (unsigned suffix = 0; suffix < 128; ++suffix)
                {
                    const auto name = suffix ? L"d3d11-frame-timing-" + std::to_wstring(suffix) + L".csv" :
                                               L"d3d11-frame-timing.csv";
                    if (MoveFileExW(stage.c_str(), (path_ / name).c_str(), 0))
                    {
                        published = true;
                        break;
                    }
                    const auto error = GetLastError();
                    if (error != ERROR_ALREADY_EXISTS && error != ERROR_FILE_EXISTS)
                        break;
                }
            if (!published)
                DeleteFileW(stage.c_str()); // only the temporary created by this capture
        }
        if (!published)
            status = "write_error";
        const auto metadata = path_ / L"d3d11-frame-timing-status.txt";
        std::ofstream out(metadata, std::ios::app);
        out << "DirectX 11 timing: status=" << status << " requested=" << requested_ << " submitted=" << submitted_
            << " valid=" << samples_.size() << " rejected=" << rejected_ << " busy=" << busy_ << " pending=" << pending_ << '\n';
    }

    void Finish(std::string_view status)
    {
        finished_ = true;
        active_ = nullptr;
        Publish(status);
    }

  public:
    FrameTiming(ID3D11Device &device, ID3D11DeviceContext &context, const std::filesystem::path &path,
                uint32_t warmup, uint32_t samples)
        : context_(context), path_(path), warmup_(warmup), requested_(samples)
    {
        samples_.reserve(requested_);
        const D3D11_QUERY_DESC timestamp{D3D11_QUERY_TIMESTAMP, 0};
        const D3D11_QUERY_DESC disjoint{D3D11_QUERY_TIMESTAMP_DISJOINT, 0};
        for (auto &slot : slots_)
            if (FAILED(device.CreateQuery(&timestamp, &slot.first)) || FAILED(device.CreateQuery(&timestamp, &slot.last)) ||
                FAILED(device.CreateQuery(&disjoint, &slot.disjoint)))
            {
                Finish("unavailable");
                break;
            }
    }

    ~FrameTiming()
    {
        if (!finished_)
            try { Finish("shutdown"); } catch (...) {}
    }

    void Begin()
    {
        if (finished_)
            return;
        if (active_)
        {
            Finish("render_error");
            return;
        }
        Collect();
        if (finished_)
            return;
        if (samples_.size() == requested_ && !pending_)
        {
            Finish("complete");
            return;
        }
        if (++frame_ > warmup_ + requested_ + 120)
        {
            Finish("frame_limit");
            return;
        }
        if (frame_ <= warmup_ || samples_.size() + pending_ >= requested_)
            return;
        if (pending_ == SlotCount)
        {
            ++busy_;
            return;
        }
        auto &slot = slots_[(read_ + pending_) % SlotCount];
        context_.Begin(slot.disjoint.Get());
        context_.End(slot.first.Get()); // D3D11 timestamps use End, not Begin.
        slot.frame = frame_;
        slot.presentCpuMs = -1.0;
        slot.start = Clock::now();
        active_ = &slot;
    }

    void End()
    {
        if (!active_)
            return;
        auto &slot = *active_;
        active_ = nullptr;
        slot.cpuMs = std::chrono::duration<double, std::milli>(Clock::now() - slot.start).count();
        context_.End(slot.last.Get());
        context_.End(slot.disjoint.Get());
        ++submitted_;
        ++pending_;
    }

    bool WantsPresentTiming() const
    {
        if (finished_ || active_ || !pending_)
            return false;
        const auto &last = slots_[(read_ + pending_ - 1) % SlotCount];
        return last.frame == frame_ && last.presentCpuMs < 0.0;
    }

    void RecordPresent(double elapsedMs)
    {
        // End and Present run on the same thread, before the next Begin can collect the query.
        slots_[(read_ + pending_ - 1) % SlotCount].presentCpuMs = elapsedMs;
    }
};

RenderDevice::~RenderDevice() = default;

void RenderDevice::ConfigureTiming(const std::filesystem::path &logDirectory, uint32_t warmupFrames, uint32_t sampleFrames)
{
    if (sampleFrames)
        timing_ = std::make_unique<FrameTiming>(*device_.Get(), *context_.Get(), logDirectory, warmupFrames, sampleFrames);
}

void RenderDevice::EndFrameTiming()
{
    if (timing_)
        timing_->End();
}

RenderDevice::RenderDevice(HWND window, bool software, bool fastContact, bool lodContact)
{
    constexpr D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    Check(D3D11CreateDevice(nullptr, software ? D3D_DRIVER_TYPE_WARP : D3D_DRIVER_TYPE_HARDWARE,
                            nullptr, 0, levels, ARRAYSIZE(levels), D3D11_SDK_VERSION,
                            &device_, &featureLevel_, &context_), "D3D11CreateDevice");
    ComPtr<IDXGIDevice> dxgiDevice;
    Check(device_.As(&dxgiDevice), "Query DXGI device");
    ComPtr<IDXGIAdapter> adapter;
    Check(dxgiDevice->GetAdapter(&adapter), "GetAdapter");
    ComPtr<IDXGIFactory2> factory;
    Check(adapter->GetParent(IID_PPV_ARGS(&factory)), "Get DXGI factory");
    DXGI_SWAP_CHAIN_DESC1 swap{};
    swap.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    swap.SampleDesc.Count = 1;
    swap.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    swap.BufferCount = 2;
    swap.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
    Check(factory->CreateSwapChainForHwnd(device_.Get(), window, &swap, nullptr, nullptr, &swapChain_),
          "CreateSwapChainForHwnd");
    Check(factory->MakeWindowAssociation(window, DXGI_MWA_NO_ALT_ENTER), "MakeWindowAssociation");

    const auto vs = Compile("vs", "vs_5_0");
    const D3D_SHADER_MACRO contactFastDefines[] = {{"WB_CONTACT_FAST", "1"}, {nullptr, nullptr}};
    const D3D_SHADER_MACRO contactLodDefines[] = {{"WB_CONTACT_LOD", "1"}, {nullptr, nullptr}};
    const auto ps = Compile("ps", "ps_5_0", lodContact ? contactLodDefines : (fastContact ? contactFastDefines : nullptr));
    Check(device_->CreateVertexShader(vs->GetBufferPointer(), vs->GetBufferSize(), nullptr, &vertex_), "CreateVertexShader");
    Check(device_->CreatePixelShader(ps->GetBufferPointer(), ps->GetBufferSize(), nullptr, &pixel_), "CreatePixelShader");
    const auto skyVS = Compile("skyVS", "vs_5_0");
    const auto skyPS = Compile("skyPS", "ps_5_0");
    Check(device_->CreateVertexShader(skyVS->GetBufferPointer(), skyVS->GetBufferSize(), nullptr, &skyVertex_),
          "Create sky vertex shader");
    Check(device_->CreatePixelShader(skyPS->GetBufferPointer(), skyPS->GetBufferSize(), nullptr, &skyPixel_),
          "Create sky pixel shader");
    const D3D11_INPUT_ELEMENT_DESC format[] = {
        {"POSITION", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, offsetof(Vertex, position), D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"NORMAL", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, offsetof(Vertex, normal), D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"COLOR", 0, DXGI_FORMAT_R8G8B8A8_UNORM, 0, offsetof(Vertex, color), D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 0, DXGI_FORMAT_R32G32_FLOAT, 0, offsetof(Vertex, uv), D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"BLENDINDICES", 0, DXGI_FORMAT_R8G8B8A8_UINT, 0, offsetof(Vertex, joints), D3D11_INPUT_PER_VERTEX_DATA, 0},
        {"BLENDWEIGHT", 0, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, offsetof(Vertex, weights), D3D11_INPUT_PER_VERTEX_DATA, 0}};
    Check(device_->CreateInputLayout(format, ARRAYSIZE(format), vs->GetBufferPointer(), vs->GetBufferSize(), &layout_),
          "CreateInputLayout");
    const auto depthVS = Compile("depthVS", "vs_5_0");
    Check(device_->CreateVertexShader(depthVS->GetBufferPointer(), depthVS->GetBufferSize(), nullptr, &depthVertex_),
          "Create depth-only vertex shader");
    const D3D11_INPUT_ELEMENT_DESC depthFormat[] = {format[0], format[4], format[5]};
    Check(device_->CreateInputLayout(depthFormat, ARRAYSIZE(depthFormat), depthVS->GetBufferPointer(),
                                     depthVS->GetBufferSize(), &depthLayout_), "Create depth-only input layout");
    D3D11_BUFFER_DESC constants{};
    constants.ByteWidth = sizeof(Constants);
    constants.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    Check(device_->CreateBuffer(&constants, nullptr, &constants_), "Create constant buffer");
    constants.ByteWidth = sizeof(SkinConstants);
    Check(device_->CreateBuffer(&constants, nullptr, &skin_), "Create skin constant buffer");
    constants.ByteWidth = sizeof(LightConstants);
    Check(device_->CreateBuffer(&constants, nullptr, &lighting_), "Create frame lighting constant buffer");
    constants.ByteWidth = sizeof(DirectX::XMFLOAT4X4);
    Check(device_->CreateBuffer(&constants, nullptr, &skyTransform_), "Create sky transform constant buffer");
    SetLightingPreset(LightingPreset::Legacy);
    constants.ByteWidth = sizeof(ShadowConstants);
    const ShadowConstants initialShadow{};
    const D3D11_SUBRESOURCE_DATA shadowInit{&initialShadow, 0, 0};
    Check(device_->CreateBuffer(&constants, &shadowInit, &shadowConstants_), "Create shadow constants");
    D3D11_RASTERIZER_DESC raster{};
    raster.FillMode = D3D11_FILL_SOLID;
    raster.CullMode = D3D11_CULL_NONE;
    raster.DepthClipEnable = TRUE;
    Check(device_->CreateRasterizerState(&raster, &raster_), "CreateRasterizerState");
    D3D11_SAMPLER_DESC sampler{};
    sampler.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR;
    sampler.AddressU = sampler.AddressV = sampler.AddressW = D3D11_TEXTURE_ADDRESS_WRAP;
    sampler.ComparisonFunc = D3D11_COMPARISON_NEVER;
    sampler.MaxLOD = D3D11_FLOAT32_MAX;
    Check(device_->CreateSamplerState(&sampler, &sampler_), "CreateSamplerState");
    D3D11_BLEND_DESC blend{};
    auto &target = blend.RenderTarget[0];
    target.BlendEnable = TRUE;
    target.SrcBlend = D3D11_BLEND_SRC_ALPHA;
    target.DestBlend = D3D11_BLEND_INV_SRC_ALPHA;
    target.BlendOp = D3D11_BLEND_OP_ADD;
    target.SrcBlendAlpha = D3D11_BLEND_ONE;
    target.DestBlendAlpha = D3D11_BLEND_INV_SRC_ALPHA;
    target.BlendOpAlpha = D3D11_BLEND_OP_ADD;
    target.RenderTargetWriteMask = D3D11_COLOR_WRITE_ENABLE_ALL;
    Check(device_->CreateBlendState(&blend, &overlayBlend_), "Create overlay blend state");
    D3D11_DEPTH_STENCIL_DESC depth{};
    depth.DepthFunc = D3D11_COMPARISON_ALWAYS;
    Check(device_->CreateDepthStencilState(&depth, &overlayDepth_), "Create overlay depth state");
    constexpr uint32_t white = 0xffffffff;
    white_ = UploadTexture(1, 1, DXGI_FORMAT_R8G8B8A8_UNORM, 4, &white);
    CreateTargets();
}

void RenderDevice::CreateTargets()
{
    ComPtr<ID3D11Texture2D> backBuffer;
    Check(swapChain_->GetBuffer(0, IID_PPV_ARGS(&backBuffer)), "GetBuffer");
    Check(device_->CreateRenderTargetView(backBuffer.Get(), nullptr, &color_), "CreateRenderTargetView");
    D3D11_TEXTURE2D_DESC desc{};
    backBuffer->GetDesc(&desc);
    width_ = desc.Width;
    height_ = desc.Height;
    desc.Format = DXGI_FORMAT_D24_UNORM_S8_UINT;
    desc.BindFlags = D3D11_BIND_DEPTH_STENCIL;
    ComPtr<ID3D11Texture2D> depthTexture;
    Check(device_->CreateTexture2D(&desc, nullptr, &depthTexture), "Create depth texture");
    Check(device_->CreateDepthStencilView(depthTexture.Get(), nullptr, &depth_), "CreateDepthStencilView");
}

void RenderDevice::Resize(UINT width, UINT height)
{
    if (!width || !height || (width == width_ && height == height_))
        return;
    context_->OMSetRenderTargets(0, nullptr, nullptr);
    color_.Reset();
    depth_.Reset();
    ID3D11ShaderResourceView *noContact = nullptr;
    context_->PSSetShaderResources(2, 1, &noContact);
    contactDepth_.Reset();
    contactView_.Reset();
    contactReady_ = false;
    Check(swapChain_->ResizeBuffers(0, width, height, DXGI_FORMAT_UNKNOWN, 0), "ResizeBuffers");
    CreateTargets();
}

Mesh RenderDevice::Upload(std::span<const Vertex> vertices, std::span<const uint32_t> indices)
{
    return {Immutable(device_.Get(), vertices, D3D11_BIND_VERTEX_BUFFER),
            Immutable(device_.Get(), indices, D3D11_BIND_INDEX_BUFFER), static_cast<UINT>(indices.size())};
}

Mesh RenderDevice::Upload(std::span<const Vertex> vertices, std::span<const uint16_t> indices)
{
    return {Immutable(device_.Get(), vertices, D3D11_BIND_VERTEX_BUFFER),
            Immutable(device_.Get(), indices, D3D11_BIND_INDEX_BUFFER), static_cast<UINT>(indices.size()),
            DXGI_FORMAT_R16_UINT};
}

TriangleIndices16 RenderDevice::UploadIndices(std::span<const uint16_t> indices)
{
    if (indices.empty() || indices.size() % 3)
        throw std::invalid_argument("Invalid 16-bit triangle index buffer");
    return {Immutable(device_.Get(), indices, D3D11_BIND_INDEX_BUFFER), static_cast<UINT>(indices.size())};
}

ComPtr<ID3D11ShaderResourceView> RenderDevice::UploadTexture(
    UINT width, UINT height, DXGI_FORMAT format, UINT pitch, const void *bytes)
{
    const D3D11_SUBRESOURCE_DATA data{bytes, pitch, 0};
    return UploadTextureMips(width, height, format, std::span(&data, 1));
}

ComPtr<ID3D11ShaderResourceView> RenderDevice::UploadTextureMips(
    UINT width, UINT height, DXGI_FORMAT format, std::span<const D3D11_SUBRESOURCE_DATA> levels)
{
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = width;
    desc.Height = height;
    desc.MipLevels = static_cast<UINT>(levels.size());
    desc.ArraySize = desc.SampleDesc.Count = 1;
    desc.Format = format;
    desc.Usage = D3D11_USAGE_IMMUTABLE;
    desc.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    ComPtr<ID3D11Texture2D> texture;
    Check(device_->CreateTexture2D(&desc, levels.data(), &texture), "Create material texture");
    ComPtr<ID3D11ShaderResourceView> view;
    Check(device_->CreateShaderResourceView(texture.Get(), nullptr, &view), "Create texture view");
    return view;
}

void RenderDevice::UpdateHudTexture(HudTexture &hud, UINT width, UINT height, const void *pixels)
{
    if (!pixels || !width || !height || width > D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION ||
        height > D3D11_REQ_TEXTURE2D_U_OR_V_DIMENSION)
        throw std::invalid_argument("Invalid BGRA HUD dimensions or pixels");

    const UINT pitch = width * 4;
    if (hud.storage && hud.width == width && hud.height == height)
    {
        // WB-RM-1801: update in command order instead of allocating a new texture and view for each changed string.
        context_->UpdateSubresource(hud.storage.Get(), 0, nullptr, pixels, pitch, 0);
        return;
    }

    HudTexture replacement;
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = width;
    desc.Height = height;
    desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.Usage = D3D11_USAGE_DEFAULT;
    desc.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    const D3D11_SUBRESOURCE_DATA data{pixels, pitch, 0};
    Check(device_->CreateTexture2D(&desc, &data, &replacement.storage), "Create HUD texture");
    Check(device_->CreateShaderResourceView(replacement.storage.Get(), nullptr, &replacement.view), "Create HUD view");
    replacement.width = width;
    replacement.height = height;
    // Keep the previous upload usable until texture and view are both ready.
    hud = std::move(replacement);
}

void RenderDevice::Begin(uint32_t background)
{
    transientUsed_ = 0;
    transientUploads_ = {};
    if (timing_)
        timing_->Begin();
    const float clear[] = {static_cast<float>((background >> 16) & 255) / 255,
                           static_cast<float>((background >> 8) & 255) / 255,
                           static_cast<float>(background & 255) / 255, 1};
    auto *target = color_.Get();
    context_->OMSetRenderTargets(1, &target, depth_.Get());
    context_->ClearRenderTargetView(target, clear);
    context_->ClearDepthStencilView(depth_.Get(), D3D11_CLEAR_DEPTH, 1, 0);
    const D3D11_VIEWPORT viewport{0, 0, static_cast<float>(width_), static_cast<float>(height_), 0, 1};
    context_->RSSetViewports(1, &viewport);
    context_->RSSetState(raster_.Get());
    context_->IASetInputLayout(layout_.Get());
    context_->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    context_->VSSetShader(vertex_.Get(), nullptr, 0);
    context_->PSSetShader(pixel_.Get(), nullptr, 0);
    auto *sampler = sampler_.Get();
    context_->PSSetSamplers(0, 1, &sampler);
    ID3D11Buffer *constants[] = {constants_.Get(), skin_.Get()};
    context_->VSSetConstantBuffers(0, ARRAYSIZE(constants), constants);
    context_->PSSetConstantBuffers(0, 1, constants);
    auto *lighting = lighting_.Get();
    context_->PSSetConstantBuffers(2, 1, &lighting);
    auto *shadow = shadowConstants_.Get();
    context_->PSSetConstantBuffers(4, 1, &shadow);
    if (contactReady_)
    {
        ID3D11ShaderResourceView *none = nullptr;
        context_->PSSetShaderResources(2, 1, &none);
        contactReady_ = false;
    }
    if (shadowReady_)
    {
        const ShadowConstants disabled{};
        context_->UpdateSubresource(shadowConstants_.Get(), 0, nullptr, &disabled, 0, 0);
        ID3D11ShaderResourceView *none = nullptr;
        context_->PSSetShaderResources(1, 1, &none);
        shadowReady_ = false;
    }
}

LightingPreset ParseLightingPreset(std::string_view name)
{
    if (name == "legacy") return LightingPreset::Legacy;
    if (name == "day") return LightingPreset::Day;
    if (name == "dusk") return LightingPreset::Dusk;
    if (name == "day-low") return LightingPreset::DayLowExposure;
    if (name == "overcast") return LightingPreset::Overcast;
    if (name == "coastal-day") return LightingPreset::CoastalDay;
    throw std::invalid_argument("D3D11 lighting preset must be legacy, day, dusk, day-low, overcast or coastal-day");
}

DirectX::XMFLOAT3 ParseSunDirection(std::string_view value)
{
    constexpr auto limit = std::bit_cast<uint32_t>(1.0f);
    constexpr auto magnitude = uint32_t{0x7fffffffu};
    const auto invalid = [] {
        return std::invalid_argument("d3d11_sun_direction requires finite X,Y,Z within [-1,1], pointing above the horizon");
    };
    if (value.empty() || value.size() > 96)
        throw invalid();
    std::array<float, 3> point{};
    for (size_t i = 0; i < point.size(); ++i)
    {
        const auto comma = value.find(',');
        if ((i + 1 == point.size()) != (comma == std::string_view::npos))
            throw invalid();
        const auto part = value.substr(0, comma);
        const auto last = part.data() + part.size();
        const auto parsed = std::from_chars(part.data(), last, point[i], std::chars_format::general);
        // Bit-level magnitude also rejects INF and NaN under /fp:fast.
        if (parsed.ec != std::errc{} || parsed.ptr != last ||
            (std::bit_cast<uint32_t>(point[i]) & magnitude) > limit)
            throw invalid();
        if (comma != std::string_view::npos)
            value.remove_prefix(comma + 1);
    }
    const auto length2 = point[0] * point[0] + point[1] * point[1] + point[2] * point[2];
    if (point[1] <= 0.0001f || length2 < 0.000001f)
        throw invalid();
    DirectX::XMFLOAT3 normalized{};
    DirectX::XMStoreFloat3(&normalized, DirectX::XMVector3Normalize(
        DirectX::XMVectorSet(point[0], point[1], point[2], 0.f)));
    return normalized;
}

namespace
{
std::array<float, 8> ParsePointLight(std::string_view value)
{
    const auto invalid = [] {
        return std::invalid_argument("d3d11_point_light requires finite X,Y,Z within [-1000,1000], radius [.1,100], nonblack linear RGB [0,1] and intensity [.01,8]");
    };
    if (value.empty() || value.size() > 192)
        throw invalid();
    std::array<float, 8> values{};
    for (size_t i = 0; i < values.size(); ++i)
    {
        const auto comma = value.find(',');
        if ((i + 1 == values.size()) != (comma == std::string_view::npos))
            throw invalid();
        const auto part = value.substr(0, comma);
        const auto last = part.data() + part.size();
        const auto parsed = std::from_chars(part.data(), last, values[i], std::chars_format::general);
        // Reject nonfinite magnitudes even when the Release build uses /fp:fast.
        if (parsed.ec != std::errc{} || parsed.ptr != last ||
            (std::bit_cast<uint32_t>(values[i]) & 0x7fffffffu) > std::bit_cast<uint32_t>(1000.f))
            throw invalid();
        if (comma != std::string_view::npos)
            value.remove_prefix(comma + 1);
    }
    const auto [x, y, z, radius, r, g, b, intensity] = values;
    if (radius < 0.1f || radius > 100.f || r < 0.f || r > 1.f || g < 0.f || g > 1.f ||
        b < 0.f || b > 1.f || std::max({r, g, b}) < 0.001f || intensity < 0.01f || intensity > 8.f)
        throw invalid();
    return values;
}
}

void RenderDevice::SetLightingPreset(LightingPreset preset, const DirectX::XMFLOAT3 *authoredSun,
                                     std::string_view authoredPoint)
{
    if (preset == LightingPreset::Legacy && authoredSun)
        throw std::invalid_argument("d3d11_sun_direction requires a non-legacy lighting preset");
    LightConstants data{};
    if (!authoredPoint.empty())
    {
        if (preset == LightingPreset::Legacy)
            throw std::invalid_argument("d3d11_point_light requires a non-legacy lighting preset");
        const auto [x, y, z, radius, r, g, b, intensity] = ParsePointLight(authoredPoint);
        data.pointPositionRadius = {x, y, z, radius};
        data.pointColorIntensity = {r, g, b, intensity};
    }
    if (preset != LightingPreset::Legacy)
    {
        const bool dusk = preset == LightingPreset::Dusk;
        const auto direction = dusk ? DirectX::XMVectorSet(0.83f, 0.29f, -0.46f, 0.f)
                                    : DirectX::XMVectorSet(-0.4f, 1.f, -0.5f, 0.f);
        DirectX::XMStoreFloat3(&data.sunDirection, DirectX::XMVector3Normalize(direction));
        // Change just the direction this preset uploads to the native shader.
        // Authored values are already validated and normalized at project boot.
        if (authoredSun)
            data.sunDirection = *authoredSun;
        data.enabled = 1;
        data.sunRadiance = dusk ? DirectX::XMFLOAT3{1.60f, 0.56f, 0.24f} : DirectX::XMFLOAT3{2.25f, 2.05f, 1.82f};
        data.skyIrradiance = dusk ? DirectX::XMFLOAT4{0.25f, 0.32f, 0.57f, 0.f}
                                  : DirectX::XMFLOAT4{0.49f, 0.64f, 0.84f, 0.f};
        data.groundIrradiance = {0.19f, 0.16f, 0.12f, 0.f};
        if (preset == LightingPreset::Overcast)
        {
            data.sunRadiance = {0.11f, 0.12f, 0.14f};
            // W stores the overcast blend for the shared sky/water radiance function.
            data.skyIrradiance = {0.63f, 0.68f, 0.76f, 1.f};
            data.groundIrradiance = {0.28f, 0.29f, 0.31f, 0.f};
        }
        if (preset == LightingPreset::CoastalDay)
        {
            // Warm directional light against cooler sea air; the spare W
            // component opts the water shader into filtered surface detail.
            data.sunRadiance = {2.30f, 2.02f, 1.66f};
            data.skyIrradiance = {0.50f, 0.66f, 0.87f, 0.f};
            data.groundIrradiance = {0.25f, 0.19f, 0.14f, 1.f};
        }
        data.exposureScale = preset == LightingPreset::DayLowExposure ? 0.40f : 1.0f;
    }
    skyEnabled_ = data.enabled != 0;
    sunDirection_ = data.sunDirection;
    context_->UpdateSubresource(lighting_.Get(), 0, nullptr, &data, 0, 0);
}

void RenderDevice::DrawSky(const DirectX::XMMATRIX &view, const DirectX::XMMATRIX &projection)
{
    if (!skyEnabled_)
        return;

    // WB-RM-1502: sky is infinitely distant; reconstruct rays using camera rotation and projection only.
    auto rotation = view;
    rotation.r[3] = DirectX::XMVectorSet(0.f, 0.f, 0.f, 1.f);
    DirectX::XMVECTOR det;
    const auto inverse = DirectX::XMMatrixInverse(&det, DirectX::XMMatrixMultiply(rotation, projection));
    const auto determinant = DirectX::XMVectorGetX(det);
    if (!std::isfinite(determinant) || std::abs(determinant) < 1e-8f)
        return;

    DirectX::XMFLOAT4X4 data;
    XMStoreFloat4x4(&data, inverse);
    context_->UpdateSubresource(skyTransform_.Get(), 0, nullptr, &data, 0, 0);
    auto *constants = skyTransform_.Get();
    context_->PSSetConstantBuffers(3, 1, &constants);
    context_->IASetInputLayout(nullptr);
    context_->VSSetShader(skyVertex_.Get(), nullptr, 0);
    context_->PSSetShader(skyPixel_.Get(), nullptr, 0);
    context_->OMSetDepthStencilState(overlayDepth_.Get(), 0);
    context_->Draw(3, 0);
    context_->OMSetDepthStencilState(nullptr, 0);
    context_->IASetInputLayout(layout_.Get());
    context_->VSSetShader(vertex_.Get(), nullptr, 0);
    context_->PSSetShader(pixel_.Get(), nullptr, 0);
}

void RenderDevice::CreateShadowResources()
{
    if (shadowDepth_)
        return;
    D3D11_TEXTURE2D_DESC texture{};
    texture.Width = texture.Height = ShadowResolution;
    texture.MipLevels = texture.ArraySize = 1;
    texture.Format = DXGI_FORMAT_R32_TYPELESS;
    texture.SampleDesc.Count = 1;
    texture.BindFlags = D3D11_BIND_DEPTH_STENCIL | D3D11_BIND_SHADER_RESOURCE;
    ComPtr<ID3D11Texture2D> storage;
    Check(device_->CreateTexture2D(&texture, nullptr, &storage), "Create sun shadow texture");
    D3D11_DEPTH_STENCIL_VIEW_DESC depth{};
    depth.Format = DXGI_FORMAT_D32_FLOAT;
    depth.ViewDimension = D3D11_DSV_DIMENSION_TEXTURE2D;
    Check(device_->CreateDepthStencilView(storage.Get(), &depth, &shadowDepth_), "Create sun shadow depth");
    D3D11_SHADER_RESOURCE_VIEW_DESC resource{};
    resource.Format = DXGI_FORMAT_R32_FLOAT;
    resource.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
    resource.Texture2D.MipLevels = 1;
    Check(device_->CreateShaderResourceView(storage.Get(), &resource, &shadowView_), "Create sun shadow resource");
    D3D11_SAMPLER_DESC comparison{};
    comparison.Filter = D3D11_FILTER_COMPARISON_MIN_MAG_MIP_POINT;
    comparison.AddressU = comparison.AddressV = comparison.AddressW = D3D11_TEXTURE_ADDRESS_BORDER;
    comparison.ComparisonFunc = D3D11_COMPARISON_LESS_EQUAL;
    std::fill_n(comparison.BorderColor, 4, 1.f);
    Check(device_->CreateSamplerState(&comparison, &shadowSampler_), "Create sun shadow sampler");
}

bool RenderDevice::BeginSunShadow(const DirectX::XMFLOAT3 &center, float span)
{
    using namespace DirectX;
    if (!skyEnabled_ || shadowPass_ || width_ == 0 || !std::isfinite(span) || span <= 0.f ||
        !std::isfinite(center.x) || !std::isfinite(center.y) || !std::isfinite(center.z))
        return false;
    CreateShadowResources();

    // WB-RM-1502: orthographic daylight coverage around the active play region; snap to shadow texels.
    const auto offset = XMLoadFloat3(&center);
    const auto sun = XMLoadFloat3(&sunDirection_);
    const auto up = std::abs(sunDirection_.y) > 0.98f ? XMVectorSet(0.f, 0.f, 1.f, 0.f)
                                                     : XMVectorSet(0.f, 1.f, 0.f, 0.f);
    auto view = XMMatrixLookToLH(XMVectorMultiplyAdd(sun, XMVectorReplicate(span), offset), XMVectorNegate(sun), up);
    const auto texelSize = span / ShadowResolution;
    auto translation = view.r[3];
    translation = XMVectorSetX(translation, std::round(XMVectorGetX(translation) / texelSize) * texelSize);
    translation = XMVectorSetY(translation, std::round(XMVectorGetY(translation) / texelSize) * texelSize);
    view.r[3] = translation;
    XMStoreFloat4x4(&lightViewProjection_, XMMatrixMultiply(view, XMMatrixOrthographicLH(span, span, 0.1f, 2.f * span)));

    // A subresource cannot be bound as a depth target and sampled at the same time.
    ID3D11ShaderResourceView *none = nullptr;
    context_->PSSetShaderResources(1, 1, &none);
    context_->OMSetRenderTargets(0, nullptr, shadowDepth_.Get());
    context_->ClearDepthStencilView(shadowDepth_.Get(), D3D11_CLEAR_DEPTH, 1.f, 0);
    const D3D11_VIEWPORT viewport{0, 0, float(ShadowResolution), float(ShadowResolution), 0, 1};
    context_->RSSetViewports(1, &viewport);
    BindDepthPipeline();
    shadowPass_ = true;
    return true;
}

void RenderDevice::DrawShadow(const Mesh &mesh, const DirectX::XMMATRIX &world)
{
    if (!shadowPass_)
        return;
    DrawDepth(mesh, world, lightViewProjection_);
}

void RenderDevice::EndSunShadow()
{
    if (!shadowPass_)
        return;
    auto *target = color_.Get();
    context_->OMSetRenderTargets(1, &target, depth_.Get());
    const D3D11_VIEWPORT viewport{0, 0, float(width_), float(height_), 0, 1};
    context_->RSSetViewports(1, &viewport);
    RestoreColorPipeline();
    auto *view = shadowView_.Get();
    context_->PSSetShaderResources(1, 1, &view);
    auto *sampler = shadowSampler_.Get();
    context_->PSSetSamplers(1, 1, &sampler);
    const ShadowConstants data{lightViewProjection_, 1, 1.f / ShadowResolution, 0.00013f, 0};
    context_->UpdateSubresource(shadowConstants_.Get(), 0, nullptr, &data, 0, 0);
    shadowReady_ = true;
    shadowPass_ = false;
}

bool RenderDevice::BeginContactDepth(const DirectX::XMMATRIX &viewProjection)
{
    if (!skyEnabled_ || contactPass_ || shadowPass_ || !width_ || !height_)
        return false;
    DirectX::XMVECTOR det;
    const auto inverse = DirectX::XMMatrixInverse(&det, viewProjection);
    const auto determinant = DirectX::XMVectorGetX(det);
    if (!std::isfinite(determinant) || determinant == 0)
        return false;
    if (!contactConstants_)
    {
        D3D11_BUFFER_DESC desc{};
        desc.ByteWidth = sizeof(ContactConstants);
        desc.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        Check(device_->CreateBuffer(&desc, nullptr, &contactConstants_), "Create contact constants");
    }
    if (!contactDepth_)
    {
        D3D11_TEXTURE2D_DESC desc{};
        desc.Width = width_;
        desc.Height = height_;
        desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
        desc.Format = DXGI_FORMAT_R32_TYPELESS;
        desc.BindFlags = D3D11_BIND_DEPTH_STENCIL | D3D11_BIND_SHADER_RESOURCE;
        ComPtr<ID3D11Texture2D> texture;
        Check(device_->CreateTexture2D(&desc, nullptr, &texture), "Create contact depth texture");
        D3D11_DEPTH_STENCIL_VIEW_DESC depth{};
        depth.Format = DXGI_FORMAT_D32_FLOAT;
        depth.ViewDimension = D3D11_DSV_DIMENSION_TEXTURE2D;
        Check(device_->CreateDepthStencilView(texture.Get(), &depth, &contactDepth_), "Create contact depth view");
        D3D11_SHADER_RESOURCE_VIEW_DESC resource{};
        resource.Format = DXGI_FORMAT_R32_FLOAT;
        resource.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
        resource.Texture2D.MipLevels = 1;
        Check(device_->CreateShaderResourceView(texture.Get(), &resource, &contactView_), "Create contact texture view");
    }
    XMStoreFloat4x4(&contactViewProjection_, viewProjection);
    ContactConstants data{};
    XMStoreFloat4x4(&data.inverseViewProjection, inverse);
    data.size = {float(width_), float(height_)};
    context_->UpdateSubresource(contactConstants_.Get(), 0, nullptr, &data, 0, 0);

    // Keep sample depth separate from the live depth that already contains water.
    ID3D11ShaderResourceView *none = nullptr;
    context_->PSSetShaderResources(2, 1, &none);
    context_->OMSetRenderTargets(0, nullptr, contactDepth_.Get());
    context_->ClearDepthStencilView(contactDepth_.Get(), D3D11_CLEAR_DEPTH, 1.f, 0);
    BindDepthPipeline();
    contactReady_ = false;
    contactPass_ = true;
    return true;
}

void RenderDevice::DrawContactDepth(const Mesh &mesh, const DirectX::XMMATRIX &world)
{
    if (!contactPass_)
        return;
    DrawDepth(mesh, world, contactViewProjection_);
}

void RenderDevice::EndContactDepth()
{
    if (!contactPass_)
        return;
    auto *target = color_.Get();
    context_->OMSetRenderTargets(1, &target, depth_.Get());
    RestoreColorPipeline();
    auto *view = contactView_.Get();
    context_->PSSetShaderResources(2, 1, &view);
    auto *constants = contactConstants_.Get();
    context_->PSSetConstantBuffers(5, 1, &constants);
    contactReady_ = true;
    contactPass_ = false;
}

void RenderDevice::SetSkin(std::span<const DirectX::XMFLOAT4X4> joints)
{
    // Static frames request the disabled state each time. The GPU buffer is
    // unchanged until an active pose is uploaded, even across target resize.
    if (joints.empty() && skinDisabledUploaded_)
        return;
    SkinConstants data{};
    if (joints.size() > ARRAYSIZE(data.bones))
        throw std::invalid_argument("Too many joints");
    std::copy(joints.begin(), joints.end(), data.bones);
    data.enabled = joints.empty() ? 0 : 1;
    context_->UpdateSubresource(skin_.Get(), 0, nullptr, &data, 0, 0);
    skinDisabledUploaded_ = joints.empty();
    ++skinUploadCount_;
}

void RenderDevice::BindDraw(const DirectX::XMMATRIX &world, const DirectX::XMMATRIX &viewProjection,
                            ID3D11ShaderResourceView *texture, bool unlit, const DirectX::XMFLOAT3 *waterEye,
                            bool authoredShore, bool alphaMask)
{
    Constants data{};
    XMStoreFloat4x4(&data.world, world);
    XMStoreFloat4x4(&data.viewProjection, viewProjection);
    data.unlit = unlit ? 1 : 0;
    data.alphaMask = alphaMask ? 1 : 0;
    data.waterSurface = waterEye ? 1 : 0;
    data.waterShore = waterEye && authoredShore ? 1 : 0;
    if (waterEye)
        data.waterEye = {waterEye->x, waterEye->y, waterEye->z, 1.f};
    // Never sample the main camera's depth during a draw made with another camera.
    data.contactEnabled = contactReady_ && !unlit &&
        std::memcmp(&data.viewProjection, &contactViewProjection_, sizeof(data.viewProjection)) == 0;
    context_->UpdateSubresource(constants_.Get(), 0, nullptr, &data, 0, 0);
    auto *view = texture ? texture : white_.Get();
    context_->PSSetShaderResources(0, 1, &view);
}

void RenderDevice::BindDepthPipeline()
{
    context_->IASetInputLayout(depthLayout_.Get());
    context_->VSSetShader(depthVertex_.Get(), nullptr, 0);
    context_->PSSetShader(nullptr, nullptr, 0);
}

void RenderDevice::RestoreColorPipeline()
{
    context_->IASetInputLayout(layout_.Get());
    context_->VSSetShader(vertex_.Get(), nullptr, 0);
    context_->PSSetShader(pixel_.Get(), nullptr, 0);
}

void RenderDevice::DrawDepth(const Mesh &mesh, const DirectX::XMMATRIX &world,
                             const DirectX::XMFLOAT4X4 &viewProjection)
{
    // WB-RM-1801: no color material, texture binding or contact camera check in depth passes.
    Constants data{};
    XMStoreFloat4x4(&data.world, world);
    data.viewProjection = viewProjection;
    context_->UpdateSubresource(constants_.Get(), 0, nullptr, &data, 0, 0);
    BindIndexedMesh(mesh);
    context_->DrawIndexed(mesh.indexCount, 0, 0);
}

void RenderDevice::BindIndexedMesh(const Mesh &mesh)
{
    auto *vertices = mesh.vertices.Get();
    constexpr UINT stride = sizeof(Vertex), offset = 0;
    context_->IASetVertexBuffers(0, 1, &vertices, &stride, &offset);
    context_->IASetIndexBuffer(mesh.indices.Get(), mesh.indexFormat, 0);
}

void RenderDevice::Draw(const Mesh &mesh, UINT first, UINT count, ID3D11ShaderResourceView *texture,
                        const DirectX::XMMATRIX &world, const DirectX::XMMATRIX &viewProjection, bool alphaMask)
{
    BindDraw(world, viewProjection, texture, false, nullptr, false, alphaMask);
    BindIndexedMesh(mesh);
    context_->DrawIndexed(count, first, 0);
}

void RenderDevice::DrawColoredTriangles(std::span<const Vertex> vertices, const DirectX::XMMATRIX &world,
                                        const DirectX::XMMATRIX &viewProjection, const TriangleIndices16 *indices)
{
    BindDraw(world, viewProjection, nullptr, true);
    DrawTransient(vertices, indices);
}

bool RenderDevice::DrawHarborWater(std::span<const Vertex> vertices, const DirectX::XMMATRIX &world,
                                  const DirectX::XMMATRIX &view, const DirectX::XMMATRIX &projection,
                                  bool authoredShore, const TriangleIndices16 *indices)
{
    if (!skyEnabled_)
        return false;
    const auto inverseView = DirectX::XMMatrixInverse(nullptr, view);
    DirectX::XMFLOAT3 eye;
    DirectX::XMStoreFloat3(&eye, inverseView.r[3]);
    if (!std::isfinite(eye.x) || !std::isfinite(eye.y) || !std::isfinite(eye.z))
        return false;
    BindDraw(world, DirectX::XMMatrixMultiply(view, projection), nullptr, true, &eye, authoredShore);
    DrawTransient(vertices, indices);
    return true;
}

void RenderDevice::DrawTransient(std::span<const Vertex> vertices, const TriangleIndices16 *indices)
{
    if (vertices.empty() || (!indices && vertices.size() % 3) ||
        vertices.size_bytes() > std::numeric_limits<UINT>::max())
        throw std::invalid_argument("Invalid transient triangle buffer");
    const auto size = static_cast<UINT>(vertices.size_bytes());
    if (size > transientCapacity_)
    {
        D3D11_BUFFER_DESC desc{};
        const auto capacity = std::bit_ceil(std::max<uint64_t>(4096, size));
        desc.ByteWidth = static_cast<UINT>(std::min<uint64_t>(capacity, std::numeric_limits<UINT>::max()));
        desc.Usage = D3D11_USAGE_DYNAMIC;
        desc.BindFlags = D3D11_BIND_VERTEX_BUFFER;
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
        ComPtr<ID3D11Buffer> replacement;
        Check(device_->CreateBuffer(&desc, nullptr, &replacement), "Create transient buffer");
        transient_ = std::move(replacement);
        transientCapacity_ = desc.ByteWidth;
        transientUsed_ = 0;
        ++transientUploads_.allocations;
    }
    // Earlier draws may still read their regions. Append only into unused bytes;
    // starting or wrapping the stream discards the previous backing storage.
    const UINT offset = size <= transientCapacity_ - transientUsed_ ? transientUsed_ : 0;
    const auto mode = offset ? D3D11_MAP_WRITE_NO_OVERWRITE : D3D11_MAP_WRITE_DISCARD;
    D3D11_MAPPED_SUBRESOURCE mapped{};
    Check(context_->Map(transient_.Get(), 0, mode, 0, &mapped), "Map transient buffer");
    std::memcpy(static_cast<std::byte *>(mapped.pData) + offset, vertices.data(), size);
    context_->Unmap(transient_.Get(), 0);
    transientUsed_ = offset + size;
    if (offset)
        ++transientUploads_.appends;
    else
        ++transientUploads_.discards;
    auto *buffer = transient_.Get();
    constexpr UINT stride = sizeof(Vertex);
    context_->IASetVertexBuffers(0, 1, &buffer, &stride, &offset);
    if (indices)
    {
        context_->IASetIndexBuffer(indices->buffer.Get(), DXGI_FORMAT_R16_UINT, 0);
        context_->DrawIndexed(indices->count, 0, 0);
    }
    else
    {
        context_->Draw(static_cast<UINT>(vertices.size()), 0);
    }
}

void RenderDevice::DrawPanels(ID3D11ShaderResourceView *texture, UINT textureWidth, UINT textureHeight,
                              UINT panelWidth, UINT panelHeight)
{
    if (!texture || !textureWidth || !textureHeight || !panelWidth || !panelHeight ||
        width_ <= 26 || height_ <= panelHeight * 2)
        return;
    const auto scale = std::min(1.0f, static_cast<float>(width_ - 26) / panelWidth);
    const auto width = static_cast<float>(panelWidth) * scale;
    const auto height = static_cast<float>(panelHeight) * scale;
    const auto u = static_cast<float>(panelWidth) / textureWidth;
    const auto v = static_cast<float>(panelHeight) / textureHeight;
    const auto vertex = [](float x, float y, float s, float t) {
        return Vertex{{x, y, 0}, {0, 0, 1}, 0xffffffff, {s, t}, 0, {}};
    };
    const auto top = 10.0f;
    const auto bottom = static_cast<float>(height_) - height - 10;
    const auto left = 13.0f;
    const auto right = left + width;
    const Vertex vertices[] = {
        vertex(left, top, 0, 0), vertex(right, top, u, 0), vertex(left, top + height, 0, v),
        vertex(left, top + height, 0, v), vertex(right, top, u, 0), vertex(right, top + height, u, v),
        vertex(left, bottom, 0, v), vertex(right, bottom, u, v), vertex(left, bottom + height, 0, 2 * v),
        vertex(left, bottom + height, 0, 2 * v), vertex(right, bottom, u, v), vertex(right, bottom + height, u, 2 * v)};
    const auto projection = DirectX::XMMatrixOrthographicOffCenterLH(
        0, static_cast<float>(width_), static_cast<float>(height_), 0, 0, 1);
    context_->OMSetDepthStencilState(overlayDepth_.Get(), 0);
    context_->OMSetBlendState(overlayBlend_.Get(), nullptr, 0xffffffff);
    BindDraw(DirectX::XMMatrixIdentity(), projection, texture, true);
    DrawTransient(vertices);
    context_->OMSetBlendState(nullptr, nullptr, 0xffffffff);
    context_->OMSetDepthStencilState(nullptr, 0);
}

void RenderDevice::Capture(const std::filesystem::path &path)
{
    ComPtr<ID3D11Texture2D> backBuffer;
    Check(swapChain_->GetBuffer(0, IID_PPV_ARGS(&backBuffer)), "Get capture buffer");
    D3D11_TEXTURE2D_DESC desc{};
    backBuffer->GetDesc(&desc);
    desc.BindFlags = 0;
    desc.Usage = D3D11_USAGE_STAGING;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    ComPtr<ID3D11Texture2D> capture;
    Check(device_->CreateTexture2D(&desc, nullptr, &capture), "Create capture texture");
    std::vector<char> pixels(static_cast<size_t>(width_) * height_ * 3);
    context_->CopyResource(capture.Get(), backBuffer.Get());
    D3D11_MAPPED_SUBRESOURCE mapped{};
    Check(context_->Map(capture.Get(), 0, D3D11_MAP_READ, 0, &mapped), "Map capture");
    for (UINT y = 0; y < height_; ++y)
    {
        const auto *row = static_cast<const char *>(mapped.pData) + static_cast<size_t>(y) * mapped.RowPitch;
        for (UINT x = 0; x < width_; ++x)
        {
            std::copy_n(row + 4 * x, 3, pixels.data() + (static_cast<size_t>(y) * width_ + x) * 3);
        }
    }
    context_->Unmap(capture.Get(), 0);
    std::ofstream out(path, std::ios::binary);
    out << "P6\n" << width_ << ' ' << height_ << "\n255\n";
    out.write(pixels.data(), static_cast<std::streamsize>(pixels.size()));
    if (!out)
        throw std::runtime_error("Cannot write capture");
}

void RenderDevice::Present(bool vsync)
{
    auto *frameTiming = storm::diag::FramePresentTiming::Active();
    const bool recordGpuSample = timing_ && timing_->WantsPresentTiming();
    if (!frameTiming && !recordGpuSample)
    {
        Check(swapChain_->Present(vsync ? 1 : 0, 0), "Present");
        return;
    }
    using Clock = std::chrono::steady_clock;
    const auto started = Clock::now();
    const auto result = swapChain_->Present(vsync ? 1 : 0, 0);
    const auto elapsedMs = std::chrono::duration<double, std::milli>(Clock::now() - started).count();
    if (frameTiming)
        frameTiming->Record(elapsedMs);
    if (recordGpuSample)
        timing_->RecordPresent(elapsedMs);
    Check(result, "Present");
}
}
