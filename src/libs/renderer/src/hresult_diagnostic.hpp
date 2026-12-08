#pragma once

#ifdef _WIN32

#include <d3d9.h>

namespace windsbay
{
struct HResultDiagnostic
{
    static constexpr unsigned long messageSize = 256;
    unsigned long code;
    char message[messageSize];
};

inline HResultDiagnostic DescribeHResult(HRESULT result) noexcept
{
    HResultDiagnostic diagnostic{static_cast<unsigned long>(result), {}};

    // D3D9 compatibility interfaces still report these codes. The Windows
    // system message table does not consistently describe their facility.
    const char *fallback = "No system message";
    switch (result)
    {
    case D3DERR_INVALIDCALL: fallback = "D3DERR_INVALIDCALL"; break;
    case D3DERR_NOTAVAILABLE: fallback = "D3DERR_NOTAVAILABLE"; break;
    case D3DERR_DEVICELOST: fallback = "D3DERR_DEVICELOST"; break;
    case D3DERR_DEVICENOTRESET: fallback = "D3DERR_DEVICENOTRESET"; break;
    case D3DERR_OUTOFVIDEOMEMORY: fallback = "D3DERR_OUTOFVIDEOMEMORY"; break;
    default: break;
    }

    // Keep diagnostics ANSI for Trace's narrow printf contract. Ignore
    // message inserts and flatten line breaks so one failure is one log line.
    const auto messageId = HRESULT_FACILITY(result) == FACILITY_WIN32 ? HRESULT_CODE(result) : diagnostic.code;
    auto length = FormatMessageA(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS, nullptr,
                                 messageId, 0, diagnostic.message, HResultDiagnostic::messageSize, nullptr);
    while (length && (diagnostic.message[length - 1] == '\r' || diagnostic.message[length - 1] == '\n' ||
                      diagnostic.message[length - 1] == '\t' || diagnostic.message[length - 1] == ' '))
        --length;
    if (length)
    {
        for (unsigned long i = 0; i < length; ++i)
            if (diagnostic.message[i] == '\r' || diagnostic.message[i] == '\n' || diagnostic.message[i] == '\t')
                diagnostic.message[i] = ' ';
        diagnostic.message[length] = '\0';
    }
    else
    {
        for (unsigned long i = 0; (diagnostic.message[i] = fallback[i]) != '\0'; ++i)
        {
        }
    }
    return diagnostic;
}
} // namespace windsbay

#endif
