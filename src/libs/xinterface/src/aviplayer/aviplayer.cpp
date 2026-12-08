#include "aviplayer.h"
#include <cstdio>

#include "core.h"

#include "entity.h"
#include "shared/interface/messages.h"

#define VIDEO_DIRECTORY "resource\\videos"

int32_t AVI_GetTextureSize(int32_t width)
{
    int32_t i = 2;
    while ((width >>= 1L) > 0)
        i <<= 1L;
    return i;
}

CAviPlayer::CAviPlayer()
    : rs(nullptr), dstPnt(), lockRect(), v{}
{
    m_bContinue = true;
    m_bShowVideo = true;

    pTmpRenderTarget = nullptr;
    pTex = nullptr;
    m_bFirstDraw = true;
    m_bMakeUninitializeDD = false;
}

CAviPlayer::~CAviPlayer()
{
    ReleaseAll();
}

bool CAviPlayer::Init()
{
    if ((rs = static_cast<VDX9RENDER *>(core.GetService("dx9render"))) == nullptr)
    {
        throw std::runtime_error("Can`t create render service");
    }

    // core.LayerCreate("vRealize",true,false);
    core.SetLayerType(VIDEO_REALIZE, layer_type_t::realize);
    core.AddToLayer(VIDEO_REALIZE, GetId(), -1);

    // core.LayerCreate("vExecute",true,false);
    core.SetLayerType(VIDEO_EXECUTE, layer_type_t::execute);
    core.AddToLayer(VIDEO_EXECUTE, GetId(), 1);

    if (!GetInterfaces())
    {
        m_bContinue = false;
        CleanupInterfaces();
    }

    return true;
}

void CAviPlayer::Execute(uint32_t delta_time)
{
    if (m_bContinue == false)
    {
        CleanupInterfaces();
        core.Event("ievntEndVideo");
    }
}

void CAviPlayer::Realize(uint32_t delta_time)
{
    // No AVI decoder is activated; do not keep a frame callback waiting for a sample.
    m_bContinue = false;
}

uint64_t CAviPlayer::ProcessMessage(MESSAGE &message)
{
    switch (message.Long())
    {
    case MSG_SET_VIDEO_PLAY: {
        const std::string &param = message.String();
        const std::string vidName = fmt::format("{}\\{}", VIDEO_DIRECTORY, param);
        filename = vidName;
        if (!PlayMedia(vidName.c_str()))
        {
            CleanupInterfaces();
            core.PostEvent("ievntEndVideo", 1, nullptr);
        }
        break;
    }
    case MSG_SET_VIDEO_FLAGS: {
        constexpr auto loop_flag = 1 << 0;
        auto flags = message.Long();
        bLoop = flags & loop_flag;
        break;
    }
    }
    return 0;
}

bool CAviPlayer::PlayMedia(const char *fileName)
{
    // GetInterfaces refuses the retired DirectDraw backend. Play requests
    // must keep failing through ProcessMessage's existing end-video event.
    return false;
}

bool CAviPlayer::GetInterfaces()
{
    // The inherited AVI path required DirectDraw. Fail cleanly until a modern decoder is connected.
    core.Trace("Legacy DirectDraw AVI playback is not supported by WindsBay D3D11");
    return false;
}

void CAviPlayer::CleanupInterfaces()
{
    m_bMakeUninitializeDD = false;
}

void CAviPlayer::ReleaseAll()
{
    CleanupInterfaces();
}
