#include "gpu_frame_timer.h"

#ifdef _WIN32
#include <spdlog/spdlog.h>
#include <windows.h>

#include <algorithm>
#include <iomanip>
#include <locale>
#include <sstream>
#include <stdexcept>
#include <string>
#include <system_error>
#include <utility>

namespace storm
{
GpuFrameTimer::GpuFrameTimer(IDirect3DDevice9 &device, std::filesystem::path output, uint32_t warmupFrames,
                             uint32_t sampleFrames)
    : output_(std::move(output)), warmupFrames_(warmupFrames), sampleFrames_(sampleFrames)
{
    for (auto &slot : slots_)
    {
        slot.begin = MakeQuery(device, D3DQUERYTYPE_TIMESTAMP);
        slot.end = MakeQuery(device, D3DQUERYTYPE_TIMESTAMP);
        slot.frequency = MakeQuery(device, D3DQUERYTYPE_TIMESTAMPFREQ);
        slot.disjoint = MakeQuery(device, D3DQUERYTYPE_TIMESTAMPDISJOINT);
        if (!slot.begin || !slot.end || !slot.frequency || !slot.disjoint)
        {
            Finish("unavailable");
            return;
        }
    }
    samples_.reserve(sampleFrames_);
}

GpuFrameTimer::QueryPtr GpuFrameTimer::MakeQuery(IDirect3DDevice9 &device, D3DQUERYTYPE type)
{
    IDirect3DQuery9 *query = nullptr;
    if (FAILED(device.CreateQuery(type, &query)))
        return {};
    return QueryPtr(query);
}

void GpuFrameTimer::Begin()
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
    if (submitted_ == sampleFrames_ && pending_ == 0)
    {
        Finish("complete");
        return;
    }
    if (++frame_ > warmupFrames_ + sampleFrames_ + ExtraFrames)
    {
        Finish("frame_limit");
        return;
    }
    if (frame_ <= warmupFrames_ || submitted_ == sampleFrames_)
        return;
    if (pending_ == SlotCount)
    {
        ++busy_;
        return;
    }

    auto &slot = slots_[(oldest_ + pending_) % SlotCount];
    if (FAILED(slot.disjoint->Issue(D3DISSUE_BEGIN)) || FAILED(slot.begin->Issue(D3DISSUE_END)))
    {
        Finish("issue_error");
        return;
    }
    slot.frame = frame_;
    slot.cpuStart = Clock::now();
    active_ = &slot;
}

void GpuFrameTimer::End()
{
    if (!active_)
        return;

    auto &slot = *active_;
    active_ = nullptr;
    slot.cpuMs = std::chrono::duration<double, std::milli>(Clock::now() - slot.cpuStart).count();
    if (FAILED(slot.end->Issue(D3DISSUE_END)) || FAILED(slot.frequency->Issue(D3DISSUE_END)) ||
        FAILED(slot.disjoint->Issue(D3DISSUE_END)))
    {
        Finish("issue_error");
        return;
    }
    ++pending_;
    ++submitted_;
}

void GpuFrameTimer::Collect()
{
    while (pending_ != 0)
    {
        const auto &slot = slots_[oldest_];
        UINT64 begin = 0, end = 0, frequency = 0;
        BOOL disjoint = TRUE;
        // A later frame will poll again. No flush or wait is needed here.
        const HRESULT result = slot.disjoint->GetData(&disjoint, sizeof(disjoint), 0);
        if (result == S_FALSE)
            return;
        if (FAILED(result))
        {
            Finish("read_error");
            return;
        }
        const std::array status{
            slot.begin->GetData(&begin, sizeof(begin), 0),
            slot.end->GetData(&end, sizeof(end), 0),
            slot.frequency->GetData(&frequency, sizeof(frequency), 0),
        };
        if (std::ranges::any_of(status, [](HRESULT value) { return FAILED(value); }))
        {
            Finish("read_error");
            return;
        }
        if (std::ranges::any_of(status, [](HRESULT value) { return value != S_OK; }))
            return;

        if (disjoint || frequency == 0 || end <= begin)
            ++rejected_;
        else
            samples_.push_back({slot.frame, slot.cpuMs, 1000.0 * static_cast<double>(end - begin) / frequency});

        oldest_ = (oldest_ + 1) % SlotCount;
        --pending_;
    }
}

void GpuFrameTimer::WriteSamples() const
{
    std::ostringstream csv;
    csv.exceptions(std::ios::failbit | std::ios::badbit);
    csv.imbue(std::locale::classic());
    csv << "frame,cpu_scope_ms,gpu_render_ms\n" << std::setprecision(10);
    for (const auto &sample : samples_)
        csv << sample.frame << ',' << sample.cpuMs << ',' << sample.gpuMs << '\n';

    const auto bytes = csv.view();
    if (bytes.size() > MAXDWORD)
        throw std::length_error("DirectX 9 timing CSV exceeds the supported write size");
    const auto size = static_cast<DWORD>(bytes.size());

    std::filesystem::path temporary;
    HANDLE file;
    for (size_t suffix = 0;; ++suffix)
    {
        temporary = output_ / (L"gpu-frame-timing-" + std::to_wstring(suffix) + L".tmp");
        file = CreateFileW(temporary.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file != INVALID_HANDLE_VALUE)
            break;
        const auto error = GetLastError();
        if (error != ERROR_FILE_EXISTS)
            throw std::system_error(static_cast<int>(error), std::system_category(), "Create timing temporary file");
    }

    try
    {
        DWORD written = 0;
        DWORD error = ERROR_SUCCESS;
        if (!WriteFile(file, bytes.data(), size, &written, nullptr))
            error = GetLastError();
        else if (written != size)
            error = ERROR_WRITE_FAULT;
        else if (!FlushFileBuffers(file))
            error = GetLastError();
        if (!CloseHandle(file) && error == ERROR_SUCCESS)
            error = GetLastError();
        if (error != ERROR_SUCCESS)
            throw std::system_error(static_cast<int>(error), std::system_category(), "Write timing temporary file");

        // Rename in the same directory without replacing an earlier capture.
        auto path = output_ / L"gpu-frame-timing.csv";
        for (size_t suffix = 1;; ++suffix)
        {
            if (MoveFileExW(temporary.c_str(), path.c_str(), 0))
                return;
            const auto renameError = GetLastError();
            if (renameError != ERROR_ALREADY_EXISTS && renameError != ERROR_FILE_EXISTS)
                throw std::system_error(static_cast<int>(renameError), std::system_category(), "Publish timing CSV");
            path = output_ / (L"gpu-frame-timing-" + std::to_wstring(suffix) + L".csv");
        }
    }
    catch (...)
    {
        DeleteFileW(temporary.c_str());
        throw;
    }
}

void GpuFrameTimer::Finish(std::string_view status)
{
    if (finished_)
        return;
    finished_ = true;
    active_ = nullptr;
    for (auto &slot : slots_)
        slot = {};

    try
    {
        WriteSamples();
    }
    catch (const std::exception &error)
    {
        spdlog::warn("Unable to write DirectX 9 timing samples: {}", error.what());
        status = "write_error";
    }
    spdlog::info("DirectX 9 timing: status={} requested={} submitted={} valid={} rejected={} busy={} pending={}",
                 status, sampleFrames_, submitted_, samples_.size(), rejected_, busy_, pending_);
}
} // namespace storm
#endif
