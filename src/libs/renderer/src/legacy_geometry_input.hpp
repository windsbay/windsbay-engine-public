#pragma once

#ifdef _WIN32

#include <DirectXMath.h>
#include <d3d9.h>

#include <bit>
#include <cstdint>

namespace windsbay::graphics
{
// Only the legacy buffer adapter interprets the D3D9 FVF ABI. The D3D11
// consumer keeps an opaque key and receives native row-major float matrices.
constexpr bool SupportsLegacyTexturedGeometry(std::uint32_t fvf) noexcept
{
    constexpr std::uint32_t required = D3DFVF_XYZ | D3DFVF_NORMAL | D3DFVF_DIFFUSE;
    return (fvf & D3DFVF_POSITION_MASK) == D3DFVF_XYZ && (fvf & required) == required &&
           (fvf & D3DFVF_TEXCOUNT_MASK) != 0 && (fvf & (D3DFVF_PSIZE | D3DFVF_SPECULAR)) == 0;
}

inline DirectX::XMFLOAT4X4 ToNativeGeometryMatrix(const D3DMATRIX &matrix) noexcept
{
    return std::bit_cast<DirectX::XMFLOAT4X4>(matrix);
}
} // namespace windsbay::graphics

#endif
