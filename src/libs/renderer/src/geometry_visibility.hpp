#pragma once

#include <DirectXMath.h>
#include <algorithm>
#include <cmath>
#include <limits>

namespace windsbay::graphics
{
struct GeometryBounds
{
    static constexpr float limit = std::numeric_limits<float>::max();
    DirectX::XMFLOAT3 minimum{limit, limit, limit};
    DirectX::XMFLOAT3 maximum{-limit, -limit, -limit};
    bool finite = true;

    void Include(const DirectX::XMFLOAT3 &position)
    {
        finite &= std::isfinite(position.x) && std::isfinite(position.y) && std::isfinite(position.z);
        minimum = {std::min(minimum.x, position.x), std::min(minimum.y, position.y),
                   std::min(minimum.z, position.z)};
        maximum = {std::max(maximum.x, position.x), std::max(maximum.y, position.y),
                   std::max(maximum.z, position.z)};
    }

    bool Outside(const DirectX::XMMATRIX &transform) const
    {
        if (!finite || minimum.x > maximum.x || DirectX::XMMatrixIsNaN(transform) ||
            DirectX::XMMatrixIsInfinite(transform))
            return false;

        using namespace DirectX;
        const auto columns = XMMatrixTranspose(transform);
        const auto x = columns.r[0], y = columns.r[1], z = columns.r[2], w = columns.r[3];
        // D3D clips against -w <= x,y <= w and 0 <= z <= w, before division.
        const XMVECTOR planes[] = {XMVectorAdd(w, x), XMVectorSubtract(w, x),
                                   XMVectorAdd(w, y), XMVectorSubtract(w, y), z, XMVectorSubtract(w, z)};
        for (const auto plane : planes)
        {
            XMFLOAT4 p;
            XMStoreFloat4(&p, plane);
            const float dx = p.x * (p.x < 0.f ? minimum.x : maximum.x);
            const float dy = p.y * (p.y < 0.f ? minimum.y : maximum.y);
            const float dz = p.z * (p.z < 0.f ? minimum.z : maximum.z);
            const float error = 0.0001f * (1.f + std::abs(dx) + std::abs(dy) + std::abs(dz) + std::abs(p.w));
            if (dx + dy + dz + p.w < -error)
                return true;
        }
        return false;
    }
};
}
