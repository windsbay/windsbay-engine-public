#pragma once

#include <chrono>
#include <filesystem>
#include <future>
#include <utility>
#include "windsbay_quest_save.h"

namespace windsbay::quest_save
{
// WB-RM-1801: one worker sees only an immutable value snapshot and final path.
// It uses the same durable writer. Destruction joins at a clean engine exit.
class AsyncSliceSave
{
  public:
    enum Status { Failed = -1, Idle = 0, Writing = 1, Committed = 2 };

    bool Begin(std::filesystem::path path, const State &state) noexcept
    {
        if (job_.valid() || !detail::ValidSlice(state))
            return false;
        try
        {
            job_ = std::async(std::launch::async, [path = std::move(path), snapshot = state] {
                return SaveSlice(path, snapshot);
            });
            return true;
        }
        catch (...)
        {
            return false;
        }
    }

    bool Pending() const noexcept { return job_.valid(); }
    Status Poll() noexcept
    {
        if (!Pending())
            return Idle;
        if (job_.wait_for(std::chrono::seconds(0)) != std::future_status::ready)
            return Writing;
        try { return job_.get() ? Committed : Failed; }
        catch (...) { return Failed; }
    }

  private:
    std::future<bool> job_;
};
} // namespace windsbay::quest_save
