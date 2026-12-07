#pragma once

namespace storm::diag
{

// The engine loop opens a sample around its own frame. Standalone viewer calls and
// other threads have no active sample, so they do not enable this CPU timing.
class FramePresentTiming
{
  public:
    FramePresentTiming() noexcept : previous_(active_)
    {
        active_ = this;
    }

    ~FramePresentTiming()
    {
        active_ = previous_;
    }

    FramePresentTiming(const FramePresentTiming &) = delete;
    FramePresentTiming &operator=(const FramePresentTiming &) = delete;

    static FramePresentTiming *Active() noexcept
    {
        return active_;
    }

    void Record(double elapsedMs) noexcept
    {
        elapsedMs_ += elapsedMs;
        ++calls_;
    }

    double Milliseconds() const noexcept
    {
        return elapsedMs_;
    }

    unsigned Calls() const noexcept
    {
        return calls_;
    }

  private:
    inline static thread_local FramePresentTiming *active_ = nullptr;
    FramePresentTiming *const previous_;
    double elapsedMs_ = 0.0;
    unsigned calls_ = 0;
};

}
