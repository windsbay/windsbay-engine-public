#include "utf8.h"
#ifdef _WIN32 // Effects
#include "effects.h"

#include "core.h"
#include "hresult_diagnostic.hpp"
#include <d3dx9.h>

#include <algorithm>
#include <climits>
#include <iterator>

struct Effects::Technique
{
    Technique(ID3DXEffect *fx, D3DXHANDLE handle, D3DXTECHNIQUE_DESC desc) : fx(fx), handle(handle), desc(desc)
    {
    }

    ID3DXEffect *fx;
    D3DXHANDLE handle;
    D3DXTECHNIQUE_DESC desc;
};

namespace
{
bool TraceEffectError(HRESULT hr, const char *file, unsigned line, const char *func, const char *expr,
                     std::string_view debugMessage)
{
    if (hr != D3D_OK && hr != S_FALSE)
    {
        const auto diagnostic = windsbay::DescribeHResult(hr);
        const auto debugLength = static_cast<int>(std::min(debugMessage.size(), static_cast<size_t>(INT_MAX)));
        core.Trace("[%s:%s:%u] HRESULT 0x%08lX: %s (%s) (%.*s)", file, func, line, diagnostic.code,
                   diagnostic.message, expr, debugLength, debugMessage.empty() ? "" : debugMessage.data());
        return true;
    }

    return false;
}
} // namespace

#define CHECKD3DERR(expr) TraceEffectError(expr, __FILE__, __LINE__, __func__, #expr, debugMsg_)

Effects::Effects(IDirect3DDevice9 *d3dDevice) : device_(d3dDevice), currentTechnique_(nullptr), currentPass_(0u)
{
}

Effects::~Effects()
{
    release();
}

void Effects::setDevice(IDirect3DDevice9 *device)
{
    device_ = device;
}

void Effects::compile(const char *fxPath)
{
    // Storm FX9 assets are not compiled by the D3D11 renderer.
    core.Trace("Skipping retired FX9 technique: %s", fxPath);
}

void Effects::release()
{
    for (auto *fx : effects_)
        fx->Release();
    effects_.clear();
    techniques_.clear();
    currentTechnique_ = nullptr;
}

bool Effects::begin(const std::string &techniqueName)
{
    // transform to lowercase to be compliant with the original code
    std::string name_in_lowercase;
    name_in_lowercase.reserve(techniqueName.length());
    std::transform(std::begin(techniqueName), std::end(techniqueName), std::back_inserter(name_in_lowercase), tolower);

    debugMsg_ = name_in_lowercase;
    const auto technique = techniques_.find(name_in_lowercase);
    if (technique == techniques_.end())
    {
        core.Trace("Warning: technique (%s) not found!", name_in_lowercase.c_str());
        return false;
    }

    currentTechnique_ = technique->second.get();
    auto *fx = currentTechnique_->fx;
    CHECKD3DERR(fx->SetTechnique(currentTechnique_->handle));

    UINT passes = 0;
    CHECKD3DERR(fx->Begin(&passes, 0));
    if (passes == 0)
    {
        core.Trace("Warning: empty technique (%s)!", name_in_lowercase.c_str());
        return false;
    }

    currentPass_ = 0;
    CHECKD3DERR(fx->BeginPass(currentPass_++));
    return true;
}

bool Effects::next()
{
    if (currentTechnique_)
    {
        debugMsg_ = currentTechnique_->desc.Name;
        auto *fx = currentTechnique_->fx;
        CHECKD3DERR(fx->EndPass());

        if (currentPass_ < currentTechnique_->desc.Passes)
        {
            CHECKD3DERR(fx->BeginPass(currentPass_++));
            return true;
        }

        CHECKD3DERR(fx->End());
        currentTechnique_ = nullptr;
    }
    return false;
}

ID3DXEffect *Effects::getEffectPointer(const std::string &techniqueName)
{
    // transform to lowercase to be compliant with the original code
    std::string name_in_lowercase;
    name_in_lowercase.reserve(techniqueName.length());
    std::transform(std::begin(techniqueName), std::end(techniqueName), std::back_inserter(name_in_lowercase), tolower);

    const auto technique = techniques_.find(name_in_lowercase);
    return technique != techniques_.end() ? technique->second->fx : nullptr;
}
#endif // _WIN32
