#include "s_device.h"

#include "core.h"
#include "entity.h"
#include "fs.h"
#include "message.h"
#include "s_import_func.h"
#include "v_s_stack.h"
#include "windsbay_async_slice_save.h"

#include <spdlog/spdlog.h>

#include <array>
#include <algorithm>
#include <string>

namespace
{
using namespace windsbay::quest_save;

State pending;
State loaded;
AsyncSliceSave sliceWriter;
unsigned pendingSlots = 0;
bool staging = false;
bool stagingSlice = false;
bool sliceProgressStaged = false;

auto QuestFile()
{
    return fs::GetSaveDataPath() / "WindsBayQuest-0.7.state";
}

auto SliceFile()
{
    return fs::GetSaveDataPath() / "WindsBaySlice-0.9.state";
}

uint32_t BeginSave(VS_STACK *stack, bool slice)
{
    std::array<float, 6> pose{};
    std::array<int, 4> flags{};
    for (auto it = flags.rbegin(); it != flags.rend(); ++it)
    {
        auto *value = stack->Pop();
        if (!value)
            return IFUNCRESULT_FAILED;
        *it = value->GetInt();
    }
    for (auto it = pose.rbegin(); it != pose.rend(); ++it)
    {
        auto *value = stack->Pop();
        if (!value)
            return IFUNCRESULT_FAILED;
        *it = value->GetFloat();
    }
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    pending = {};
    pending.heroX = pose[0];
    pending.heroZ = pose[1];
    pending.heroYaw = pose[2];
    pending.boatX = pose[3];
    pending.boatZ = pose[4];
    pending.boatYaw = pose[5];
    pending.aboard = flags[0];
    pending.questProgress = flags[1];
    pending.sourceClaimed = flags[2];
    pending.rewardPaid = flags[3];
    pendingSlots = 0;
    staging = true;
    stagingSlice = slice;
    sliceProgressStaged = false;
    result->Set(1);
    return IFUNCRESULT_OK;
}

uint32_t BeginQuestSave(VS_STACK *stack)
{
    return BeginSave(stack, false);
}

uint32_t BeginSliceSave(VS_STACK *stack)
{
    return BeginSave(stack, true);
}

uint32_t StageSliceProgress(VS_STACK *stack)
{
    auto *markers = stack->Pop();
    if (!markers)
        return IFUNCRESULT_FAILED;
    const auto count = markers->GetInt();
    auto *phase = stack->Pop();
    if (!phase)
        return IFUNCRESULT_FAILED;
    const auto route = phase->GetInt();
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    const auto accepted = staging && stagingSlice && !sliceProgressStaged;
    if (accepted)
    {
        pending.markersPassed = count;
        pending.routePhase = route;
        sliceProgressStaged = true;
    }
    else
        staging = false;
    result->Set(static_cast<int32_t>(accepted));
    return IFUNCRESULT_OK;
}

uint32_t StageQuestSlot(VS_STACK *stack)
{
    std::array<int, 3> arguments{};
    for (auto it = arguments.rbegin(); it != arguments.rend(); ++it)
    {
        auto *value = stack->Pop();
        if (!value)
            return IFUNCRESULT_FAILED;
        *it = value->GetInt();
    }
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    const auto index = arguments[0];
    if (!staging || index < 0 || index >= static_cast<int>(pending.slots.size()) ||
        (pendingSlots & (1u << index)))
    {
        staging = false;
        result->Set(0);
        return IFUNCRESULT_OK;
    }
    pending.slots[index] = {arguments[1], arguments[2]};
    pendingSlots |= 1u << index;
    result->Set(1);
    return IFUNCRESULT_OK;
}

uint32_t CommitQuestSave(VS_STACK *stack)
{
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    const auto complete = staging && pendingSlots == 0x3fu &&
        (!stagingSlice || (sliceProgressStaged && !sliceWriter.Pending()));
    staging = false;
#ifdef _WIN32
    wchar_t flag[2]{};
    const bool collect = complete && stagingSlice &&
        GetEnvironmentVariableW(L"WINDSBAY_PROFILE_DIR", nullptr, 0) > 1 &&
        GetEnvironmentVariableW(L"WINDSBAY_DIAGNOSTIC_SAVE_TIMING", flag, 2) == 1 && flag[0] == L'1';
    if (collect)
    {
        SaveTimings times;
        using Clock = std::chrono::steady_clock;
        const auto start = Clock::now();
        const bool saved = SaveSlice(SliceFile(), pending, &times);
        const auto total = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
        spdlog::info("WB_SAVE_TIMING phase={} markers={} ok={} attempts={} prepare_ms={:.4f} create_ms={:.4f} "
                     "write_ms={:.4f} flush_ms={:.4f} close_ms={:.4f} replace_ms={:.4f} total_ms={:.4f}",
                     pending.routePhase, pending.markersPassed, saved, times.attempts, times.prepareMs,
                     times.createMs, times.writeMs, times.flushMs, times.closeMs, times.replaceMs, total);
        result->Set(static_cast<int32_t>(saved));
        return IFUNCRESULT_OK;
    }
#endif
    result->Set(static_cast<int32_t>(complete && (stagingSlice ? SaveSlice(SliceFile(), pending) : Save(QuestFile(), pending))));
    return IFUNCRESULT_OK;
}

uint32_t BeginAsyncSliceSave(VS_STACK *stack)
{
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    const bool ready = staging && stagingSlice && sliceProgressStaged && pendingSlots == 0x3fu;
    staging = false;
    result->Set(static_cast<int32_t>(ready && sliceWriter.Begin(SliceFile(), pending)));
    return IFUNCRESULT_OK;
}

uint32_t PollAsyncSliceSave(VS_STACK *stack)
{
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    result->Set(static_cast<int32_t>(sliceWriter.Poll()));
    return IFUNCRESULT_OK;
}

uint32_t LoadSave(VS_STACK *stack, bool slice)
{
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    loaded = {};
    loaded.boatZ = -5.0f;
    const auto state = slice ? LoadSlice(SliceFile(), loaded) :
                               Load(QuestFile(), fs::GetSaveDataPath() / "WindsBayHarbor-0.5.state", loaded);
    switch (state)
    {
    case LoadResult::loaded:
        result->Set(1);
        break;
    case LoadResult::legacy:
        result->Set(2);
        break;
    case LoadResult::missing:
        result->Set(0);
        break;
    case LoadResult::invalid:
        result->Set(-1);
        break;
    }
    return IFUNCRESULT_OK;
}

uint32_t LoadQuestSave(VS_STACK *stack)
{
    return LoadSave(stack, false);
}

uint32_t LoadSliceSave(VS_STACK *stack)
{
    return LoadSave(stack, true);
}

uint32_t QuestSavedPose(VS_STACK *stack)
{
    auto *argument = stack->Pop();
    if (!argument)
        return IFUNCRESULT_FAILED;
    const auto index = argument->GetInt();
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    const std::array<float, 6> pose{loaded.heroX, loaded.heroZ, loaded.heroYaw,
                                    loaded.boatX, loaded.boatZ, loaded.boatYaw};
    result->Set(index >= 0 && index < static_cast<int>(pose.size()) ? pose[index] : 0.0f);
    return IFUNCRESULT_OK;
}

uint32_t QuestSavedValue(VS_STACK *stack)
{
    auto *argument = stack->Pop();
    if (!argument)
        return IFUNCRESULT_FAILED;
    const auto index = argument->GetInt();
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    const std::array<int, 4> flags{loaded.aboard, loaded.questProgress, loaded.sourceClaimed, loaded.rewardPaid};
    if (index >= 0 && index < static_cast<int>(flags.size()))
        result->Set(flags[index]);
    else if (index >= 4 && index < 4 + 2 * static_cast<int>(loaded.slots.size()))
    {
        const auto offset = index - 4;
        const auto &slot = loaded.slots[offset / 2];
        result->Set(offset % 2 == 0 ? slot.id : slot.count);
    }
    else if (index == 16)
        result->Set(loaded.routePhase);
    else if (index == 17)
        result->Set(loaded.markersPassed);
    else
        result->Set(0);
    return IFUNCRESULT_OK;
}

class WINDSBAY_QUEST_SCRIPT_LIBRARY final : public SCRIPT_LIBRIARY
{
  public:
    bool Init() override
    {
        IFUNCINFO info{};
        info.pReturnValueName = "int";
        info.nArguments = 10;
        info.pFuncName = "WindsBayBeginQuestSave";
        info.pFuncAddress = BeginQuestSave;
        core.SetScriptFunction(&info);
        info.pFuncName = "WindsBayBeginSliceSave";
        info.pFuncAddress = BeginSliceSave;
        core.SetScriptFunction(&info);
        info.nArguments = 2;
        info.pFuncName = "WindsBayStageSliceProgress";
        info.pFuncAddress = StageSliceProgress;
        core.SetScriptFunction(&info);
        info.nArguments = 3;
        info.pFuncName = "WindsBayStageQuestSlot";
        info.pFuncAddress = StageQuestSlot;
        core.SetScriptFunction(&info);
        info.nArguments = 0;
        info.pFuncName = "WindsBayCommitQuestSave";
        info.pFuncAddress = CommitQuestSave;
        core.SetScriptFunction(&info);
        info.pFuncName = "WindsBayBeginAsyncSliceSave";
        info.pFuncAddress = BeginAsyncSliceSave;
        core.SetScriptFunction(&info);
        info.pFuncName = "WindsBayPollAsyncSliceSave";
        info.pFuncAddress = PollAsyncSliceSave;
        core.SetScriptFunction(&info);
        info.pFuncName = "WindsBayLoadQuestSave";
        info.pFuncAddress = LoadQuestSave;
        core.SetScriptFunction(&info);
        info.pFuncName = "WindsBayLoadSliceSave";
        info.pFuncAddress = LoadSliceSave;
        core.SetScriptFunction(&info);
        info.nArguments = 1;
        info.pFuncName = "WindsBayQuestSavedValue";
        info.pFuncAddress = QuestSavedValue;
        core.SetScriptFunction(&info);
        info.pReturnValueName = "float";
        info.pFuncName = "WindsBayQuestSavedPose";
        info.pFuncAddress = QuestSavedPose;
        core.SetScriptFunction(&info);
        return true;
    }
};

#ifdef _WIN32
std::wstring WideQuestText(const char *text)
{
    const auto count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, nullptr, 0);
    if (count < 2 || count > 361)
        return {};
    std::wstring result(count, L'\0');
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, result.data(), count);
    result.pop_back();
    return result;
}
#endif

class WindsBayQuestHud final : public Entity
{
#ifdef _WIN32
    std::array<std::wstring, 4> text;
    bool dirty = true;
    static constexpr int textureWidth = 1024;
    static constexpr int panelWidth = 764;
    static constexpr int panelHeight = 54;
    static constexpr int textureHeight = 128;

    void PaintPanel(HDC dc, DWORD *pixels) const
    {
        std::fill_n(pixels, textureWidth * textureHeight, 0u);
        for (auto y = 0; y < 2 * panelHeight; ++y)
            std::fill_n(pixels + y * textureWidth, panelWidth, 0x00162530u);
        SetBkMode(dc, TRANSPARENT);
        for (size_t i = 0; i < text.size(); ++i)
        {
            const auto y = static_cast<LONG>(i / 2 * panelHeight + i % 2 * 23 + 5);
            RECT box{9, y, panelWidth - 8, y + 23};
            SetTextColor(dc, i % 2 == 0 ? RGB(249, 227, 178) : RGB(244, 244, 238));
            ::DrawTextW(dc, text[i].c_str(), static_cast<int>(text[i].size()), &box,
                        DT_LEFT | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS);
        }
        GdiFlush();
        for (auto y = 0; y < 2 * panelHeight; ++y)
            for (auto x = 0; x < panelWidth; ++x)
                pixels[y * textureWidth + x] |= 0xec000000u;
    }

    bool RefreshPanel()
    {
        if (!dirty)
            return true;
        const auto dc = CreateCompatibleDC(nullptr);
        if (!dc)
            return false;
        BITMAPINFO bitmapInfo{};
        bitmapInfo.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bitmapInfo.bmiHeader.biWidth = textureWidth;
        bitmapInfo.bmiHeader.biHeight = -textureHeight;
        bitmapInfo.bmiHeader.biPlanes = 1;
        bitmapInfo.bmiHeader.biBitCount = 32;
        void *bits = nullptr;
        const auto bitmap = CreateDIBSection(dc, &bitmapInfo, DIB_RGB_COLORS, &bits, nullptr, 0);
        const auto typeface = CreateFontW(-19, 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
                                          OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, ANTIALIASED_QUALITY,
                                          DEFAULT_PITCH, L"Segoe UI");
        std::vector<DWORD> nativePixels;
        if (bitmap && bits && typeface)
        {
            const auto previousBitmap = SelectObject(dc, bitmap);
            const auto previousFont = SelectObject(dc, typeface);
            auto *pixels = static_cast<DWORD *>(bits);
            PaintPanel(dc, pixels);
            nativePixels.assign(pixels, pixels + textureWidth * textureHeight);
            SelectObject(dc, previousFont);
            SelectObject(dc, previousBitmap);
        }
        if (typeface)
            DeleteObject(typeface);
        if (bitmap)
            DeleteObject(bitmap);
        DeleteDC(dc);
        if (!nativePixels.empty())
        {
            DX9RENDER::pRS->SubmitGameHud(nativePixels.data(), textureWidth, textureHeight, panelWidth, panelHeight);
            dirty = false;
        }
        return !dirty;
    }
#endif

  public:
    bool Init() override
    {
        return true;
    }

    uint64_t ProcessMessage(MESSAGE &message) override
    {
        if (message.Long() != 1)
            return 0;
#ifdef _WIN32
        for (auto &line : text)
        {
            auto incoming = WideQuestText(message.String().c_str());
            if (line != incoming)
            {
                line.swap(incoming);
                dirty = true;
            }
        }
#endif
        return 1;
    }

    void ProcessStage(Stage stage, uint32_t) override
    {
#ifdef _WIN32
        if (stage == Stage::lost_render)
            dirty = true;
        if (stage != Stage::realize || !DX9RENDER::pRS || text[0].empty())
            return;
        // The native renderer owns the HUD texture; no sprite or texture from D3DX9.
        if (DX9RENDER::pRS->UsesNativeGameGeometry() && RefreshPanel())
            DX9RENDER::pRS->SubmitGameHud(nullptr, textureWidth, textureHeight, panelWidth, panelHeight);
#endif
    }
};
} // namespace

CREATE_CLASS(WindsBayQuestHud)
CREATE_SCRIPTLIBRIARY(WINDSBAY_QUEST_SCRIPT_LIBRARY)
