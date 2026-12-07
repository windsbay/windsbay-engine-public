#include "s_device.h"
#include "harbor_water_grid.hpp"

#include "core.h"
#include "entity.h"
#include "fs.h"
#include "message.h"
#include "s_import_func.h"
#include "v_s_stack.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <limits>
#include <locale>

namespace
{
using namespace windsbay::graphics;
constexpr float waterStep = 3.0f;
constexpr float waterMinX = -36.0f;
constexpr float waterMinZ = -72.0f;
constexpr float surfaceStep = 1.5f;

// WB-RM-1503: preserve the two original swell/chop presets; lighting is independent.
float WaveHeight(float x, float z, float time, int mode)
{
    const auto swell = std::sin(0.48f*x + 0.32f*z - 1.25f*time);
    const auto chop = std::sin(0.68f*z - 0.22f*x - 1.75f*time + 0.80f);
    return mode == 1 ? 0.25f*swell + 0.14f*chop : 0.045f*swell + 0.025f*chop;
}

template <class Grid>
float SampleHarborSurface(float x, float z, Grid &&height)
{
    const auto u = (x - waterMinX) / surfaceStep;
    const auto v = (z - waterMinZ) / surfaceStep;
    const auto col = std::min(static_cast<int>(u), surfaceColumns - 2);
    const auto row = std::min(static_cast<int>(v), surfaceRows - 2);
    const auto dx = u - col;
    const auto dz = v - row;
    const auto topRight = height(row, col + 1);
    const auto bottomLeft = height(row + 1, col);
    // Match the exact diagonal and barycentric weights used by WaterGridIndices.
    if (dx + dz <= 1.f)
        return (1.f - dx - dz) * height(row, col) + dx * topRight + dz * bottomLeft;
    return (dx + dz - 1.f) * height(row + 1, col + 1) + (1.f - dz) * topRight + (1.f - dx) * bottomLeft;
}

bool InHarborSurface(float x, float z)
{
    return x >= waterMinX && z >= waterMinZ &&
           x <= waterMinX + (surfaceColumns - 1) * surfaceStep &&
           z <= waterMinZ + (surfaceRows - 1) * surfaceStep;
}

float HarborHeight(float x, float z, float time, int mode)
{
    if (!InHarborSurface(x, z))
        return WaveHeight(x, z, time, mode);
    return SampleHarborSurface(x, z, [=](int row, int col) {
        return WaveHeight(waterMinX + col * surfaceStep, waterMinZ + row * surfaceStep, time, mode);
    });
}

struct HarborState
{
    // Boat x, z, heading, occupied, hero x, z.
    std::array<float, 6> values{};

    bool Valid() const
    {
        return std::abs(values[0]) <= 25.0f && values[1] >= -50.0f && values[1] <= -3.0f &&
               std::abs(values[2]) <= 6.284f && (values[3] == 0.0f || values[3] == 1.0f) &&
               std::abs(values[4]) <= 25.0f && values[5] >= -50.0f && values[5] <= 0.0f;
    }
};

class WindsBayHarborWater final : public Entity
{
    std::array<WaterVertex, waterColumns * waterRows> vertices{};
    std::array<WaterVertex, surfaceColumns * surfaceRows> phaseVertices{};
    std::vector<WaterVertex> triangles;
    bool synchronized_ = false;
    float snapshotTime_ = 0.f;
    int snapshotMode_ = 0;

    static void SetHeight(WaterVertex &vertex, float height)
    {
        vertex.y = height;
        const auto shade = static_cast<uint32_t>((height + 1.0f) * 32.0f);
        vertex.color = 0xff104758u + (shade << 16) + (shade << 8) + shade;
    }

  public:
    bool Init() override
    {
        for (int row = 0; row < waterRows; ++row)
            for (int col = 0; col < waterColumns; ++col)
                vertices[row * waterColumns + col] = {waterMinX + col * waterStep, 0.0f,
                                                     waterMinZ + row * waterStep, 0xff28667cu};
        return DX9RENDER::pRS || core.GetService("dx9render");
    }

    uint64_t ProcessMessage(MESSAGE &message) override
    {
        const auto opcode = message.Long();
        if (opcode == 2)
        {
            // One atomic snapshot replaces the alternating batches of legacy grid rows.
            const auto time = message.Float();
            const auto mode = message.Long();
            if (!std::isfinite(time) || time < 0.f || (mode != 0 && mode != 1))
                return 0;
            if (synchronized_ && time == snapshotTime_ && mode == snapshotMode_)
                return 1;
            for (int row = 0; row < surfaceRows; ++row)
                for (int col = 0; col < surfaceColumns; ++col)
                {
                    auto &vertex = phaseVertices[row * surfaceColumns + col];
                    vertex.x = waterMinX + col * surfaceStep;
                    vertex.z = waterMinZ + row * surfaceStep;
                    SetHeight(vertex, WaveHeight(vertex.x, vertex.z, time, mode));
                }
            synchronized_ = true;
            snapshotTime_ = time;
            snapshotMode_ = mode;
            return 1;
        }
        if (opcode == 3)
        {
            // Diagnostic readback from the submitted grid, not a second analytic sample.
            const auto x = message.Float();
            const auto z = message.Float();
            const auto expected = message.Float();
            const auto time = message.Float();
            const auto mode = message.Long();
            if (!synchronized_ || !InHarborSurface(x, z) || time != snapshotTime_ || mode != snapshotMode_)
                return 0;
            const auto actual = SampleHarborSurface(x, z, [&](int row, int col) {
                return phaseVertices[row * surfaceColumns + col].y;
            });
            return std::abs(actual - expected) < 1e-5f ? 1 : 0;
        }
        if (opcode != 1)
            return 0;
        const auto row = message.Long();
        const auto col = message.Long();
        const auto height = message.Float();
        if (row < 0 || row >= waterRows || col < 0 || col >= waterColumns || !(std::abs(height) <= 1.0f))
            return 0;
        // Older project scripts still update the original grid via message 1.
        synchronized_ = false;
        SetHeight(vertices[row * waterColumns + col], height);
        return 1;
    }

    void ProcessStage(Stage stage, uint32_t) override
    {
        auto *renderer = DX9RENDER::pRS;
        if (stage != Stage::realize || !renderer)
            return;

        const auto *grid = synchronized_ ? phaseVertices.data() : vertices.data();
        D3DMATRIX previous{};
        renderer->GetTransform(D3DTS_WORLD, &previous);
        D3DMATRIX identity{};
        identity._11 = identity._22 = identity._33 = identity._44 = 1.0f;
        renderer->SetTransform(D3DTS_WORLD, &identity);
#ifdef _WIN32
        if (!renderer->SubmitHarborGrid(grid, synchronized_))
#endif
        {
            const auto indices = WaterGridIndices(synchronized_);
            triangles.resize(indices.size());
            std::transform(indices.begin(), indices.end(), triangles.begin(), [grid](uint16_t index) {
                return grid[index];
            });
            renderer->DrawPrimitiveUP(D3DPT_TRIANGLELIST, D3DFVF_XYZ | D3DFVF_DIFFUSE,
                                      static_cast<uint32_t>(indices.size() / 3), triangles.data(),
                                      sizeof(WaterVertex), "WindsBayQuay");
        }
        renderer->SetTransform(D3DTS_WORLD, &previous);
    }
};

HarborState loadedState;

auto StatePath()
{
    return fs::GetSaveDataPath() / "WindsBayHarbor-0.5.state";
}

bool WriteState(const HarborState &state)
{
    if (!state.Valid())
        return false;
    auto path = StatePath();
    std::error_code error;
    fs::create_directories(path.parent_path(), error);
    if (error)
        return false;
    auto pending = path;
    pending += "." + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) + ".pending";
    std::ofstream output(pending);
    output.imbue(std::locale::classic());
    output << "WINDSBAY-HARBOR-1" << std::setprecision(std::numeric_limits<float>::max_digits10);
    for (const auto value : state.values)
        output << ' ' << value;
    output << '\n';
    output.close();
    if (output)
    {
#ifdef _WIN32
        if (MoveFileExW(pending.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
            return true;
#else
        fs::rename(pending, path, error);
        if (!error)
            return true;
#endif
    }
    fs::remove(pending, error);
    return false;
}

bool ReadState()
{
    const auto path = StatePath();
    std::error_code error;
    if (fs::file_size(path, error) > 512 || error)
        return false;
    std::ifstream input(path);
    input.imbue(std::locale::classic());
    std::string version;
    HarborState state;
    if (!(input >> version) || version != "WINDSBAY-HARBOR-1")
        return false;
    for (auto &value : state.values)
        if (!(input >> value))
            return false;
    if (!state.Valid() || input.bad() || (input >> std::ws).peek() != std::char_traits<char>::eof())
        return false;
    loadedState = state;
    return true;
}

uint32_t SaveHarbor(VS_STACK *stack)
{
    HarborState state;
    for (auto it = state.values.rbegin(); it != state.values.rend(); ++it)
    {
        auto *value = stack->Pop();
        if (!value)
            return IFUNCRESULT_FAILED;
        *it = value->GetFloat();
    }
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    result->Set(static_cast<int32_t>(WriteState(state)));
    return IFUNCRESULT_OK;
}

uint32_t LoadHarbor(VS_STACK *stack)
{
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    result->Set(static_cast<int32_t>(ReadState()));
    return IFUNCRESULT_OK;
}

uint32_t GetHarborField(VS_STACK *stack)
{
    auto *argument = stack->Pop();
    if (!argument)
        return IFUNCRESULT_FAILED;
    const auto index = argument->GetInt();
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    result->Set(index >= 0 && index < static_cast<int>(loadedState.values.size()) ? loadedState.values[index] : 0.0f);
    return IFUNCRESULT_OK;
}

uint32_t GetHarborHeight(VS_STACK *stack)
{
    auto *value = stack->Pop();
    if (!value) return IFUNCRESULT_FAILED;
    const auto mode = value->GetInt();
    value = stack->Pop();
    if (!value) return IFUNCRESULT_FAILED;
    const auto time = value->GetFloat();
    value = stack->Pop();
    if (!value) return IFUNCRESULT_FAILED;
    const auto z = value->GetFloat();
    value = stack->Pop();
    if (!value) return IFUNCRESULT_FAILED;
    const auto x = value->GetFloat();
    auto *result = stack->Push();
    if (!result) return IFUNCRESULT_FAILED;
    const auto height = std::isfinite(x) && std::isfinite(z) && std::isfinite(time) ?
        HarborHeight(x, z, time, mode) : 0.f;
    result->Set(height);
    return IFUNCRESULT_OK;
}

class WINDSBAY_HARBOR_SCRIPT_LIBRARY final : public SCRIPT_LIBRIARY
{
  public:
    bool Init() override
    {
        IFUNCINFO info{};
        info.nArguments = 6;
        info.pReturnValueName = "int";
        info.pFuncName = "WindsBaySaveHarbor";
        info.pFuncAddress = SaveHarbor;
        core.SetScriptFunction(&info);

        info.nArguments = 0;
        info.pFuncName = "WindsBayLoadHarbor";
        info.pFuncAddress = LoadHarbor;
        core.SetScriptFunction(&info);

        info.nArguments = 1;
        info.pReturnValueName = "float";
        info.pFuncName = "WindsBayHarborField";
        info.pFuncAddress = GetHarborField;
        core.SetScriptFunction(&info);

        return true;
    }
};

// Kept separate so archived projects need not declare the new water import.
class WINDSBAY_SURFACE_SCRIPT_LIBRARY final : public SCRIPT_LIBRIARY
{
  public:
    bool Init() override
    {
        IFUNCINFO info{};
        info.nArguments = 4;
        info.pReturnValueName = "float";
        info.pFuncName = "WindsBaySurfaceHeight";
        info.pFuncAddress = GetHarborHeight;
        core.SetScriptFunction(&info);
        return true;
    }
};
} // namespace

CREATE_CLASS(WindsBayHarborWater)
CREATE_SCRIPTLIBRIARY(WINDSBAY_HARBOR_SCRIPT_LIBRARY)
CREATE_SCRIPTLIBRIARY(WINDSBAY_SURFACE_SCRIPT_LIBRARY)
