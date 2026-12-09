#include "core.h"
#include "vcollide.h"

#include "s_import_func.h"
#include "script_libriary.h"
#include "v_s_stack.h"

#include <algorithm>
#include <bit>
#include <cmath>
#include <limits>
#include <memory>

namespace
{
constexpr int32_t MaxFaces = 8192;
constexpr float Bounds = 1000000.0f;
constexpr float Miss = 2.0f;
constexpr double ContactSlop = 1.0e-5; // Legacy world/local BSP roundoff, in world units.
constexpr auto LayerCount = std::numeric_limits<uint32_t>::digits; // engine's layer bitmask
thread_local LCOLL *collecting = nullptr;

bool Bounded(const CVECTOR &point)
{
    // Integer magnitude also rejects IEEE NaN/Inf in /fp:fast MSVC builds.
    constexpr auto mask = uint32_t{0x7fffffffu};
    constexpr auto limit = std::bit_cast<uint32_t>(Bounds);
    const auto valid = [=](float v) { return (std::bit_cast<uint32_t>(v) & mask) <= limit; };
    return valid(point.x) && valid(point.y) && valid(point.z);
}

bool UnitAxes(const std::array<CVECTOR, 3> &axes, const CMatrix &transform)
{
    if (transform.m[0][3] != 0.0f || transform.m[1][3] != 0.0f ||
        transform.m[2][3] != 0.0f || transform.m[3][3] != 1.0f)
        return false;
    if (!std::all_of(axes.begin(), axes.end(), Bounded))
        return false;
    for (size_t i = 0; i < axes.size(); ++i)
        for (size_t j = i; j < axes.size(); ++j)
            if (!(std::abs((axes[i] | axes[j]) - (i == j ? 1.0f : 0.0f)) <= 0.0001f))
                return false;
    return true;
}

double TriangleHit(const DVECTOR &start, const DVECTOR &delta, double length,
                   const CVECTOR &a, const CVECTOR &b, const CVECTOR &c)
{
    const DVECTOR corner(a.x, a.y, a.z);
    const auto e1 = DVECTOR(b.x, b.y, b.z) - corner;
    const auto e2 = DVECTOR(c.x, c.y, c.z) - corner;
    const auto p = delta ^ e2;
    const auto determinant = e1 | p;
    const auto scale = std::sqrt((e1 | e1) * (e2 | e2)) * length;
    if (!(scale > 0) || std::abs(determinant) <= scale * 1.0e-12)
        return Miss;
    const auto offset = start - corner;
    const auto q = offset ^ e1;
    const auto u = (offset | p) / determinant;
    const auto v = (delta | q) / determinant;
    const auto t = (e2 | q) / determinant;
    constexpr double EdgeTolerance = 1.0e-10;
    // Do not turn a short segment into a long one: endpoint contact tolerance
    // is bounded both in world units and as a fraction of this ray.
    const auto endpointTolerance = std::min(1.0e-4, ContactSlop / length);
    if (u < -EdgeTolerance || v < -EdgeTolerance || u + v > 1.0 + EdgeTolerance ||
        t < -endpointTolerance || t > 1.0 + endpointTolerance)
        return Miss;
    return std::clamp(t, 0.0, 1.0);
}

// A scoped callback sink is needed because the original collision provider has
// no userdata. This does not make the legacy GEOS provider thread safe;
// runtime scene queries continue to run on the engine thread.
struct CollectScope
{
    explicit CollectScope(LCOLL *current) : previous(collecting) { collecting = current; }
    ~CollectScope() { collecting = previous; }
    LCOLL *previous;
};

template <bool Trace>
uint32_t ScriptLocalCollision(VS_STACK *stack)
{
    float values[Trace ? 12 : 6]{};
    for (auto i = std::size(values); i != 0; --i)
    {
        auto *value = stack->Pop();
        if (!value)
            return IFUNCRESULT_FAILED;
        values[i - 1] = value->GetFloat();
    }
    auto *index = stack->Pop();
    if (!index)
        return IFUNCRESULT_FAILED;
    const auto layer = index->GetInt();
    auto *result = stack->Push();
    if (!result)
        return IFUNCRESULT_FAILED;
    int32_t faceCount = -1;
    float distance = Miss;
    auto *service = static_cast<COLLIDE *>(core.GetService("coll"));
    if (service && layer >= 0 && layer < LayerCount)
    {
        std::unique_ptr<LOCAL_COLLIDE> query(service->CreateLocalCollide(static_cast<layer_index_t>(layer)));
        CMatrix box;
        box.Pos() = CVECTOR(values[0], values[1], values[2]);
        faceCount = query->SetBox(CVECTOR(values[3], values[4], values[5]), box);
        if constexpr (Trace)
            if (faceCount > 0)
                distance = query->Trace(CVECTOR(values[6], values[7], values[8]),
                                        CVECTOR(values[9], values[10], values[11]));
    }
    if constexpr (Trace)
        result->Set(distance);
    else
        result->Set(faceCount);
    return IFUNCRESULT_OK;
}
} // namespace

class WINDSBAY_COLLISION_SCRIPT_LIBRARY final : public SCRIPT_LIBRIARY
{
  public:
    bool Init() override
    {
        IFUNCINFO info{};
        info.nArguments = 7;
        info.pFuncName = "WindsBayCountLocalFaces";
        info.pReturnValueName = "int";
        info.pFuncAddress = ScriptLocalCollision<false>;
        core.SetScriptFunction(&info);

        info.nArguments = 13;
        info.pFuncName = "WindsBayTraceLocalFaces";
        info.pReturnValueName = "float";
        info.pFuncAddress = ScriptLocalCollision<true>;
        core.SetScriptFunction(&info);
        return true;
    }
};
CREATE_SCRIPTLIBRIARY(WINDSBAY_COLLISION_SCRIPT_LIBRARY)

LCOLL::LCOLL(layer_index_t idx) : layerIndex_(idx), col(static_cast<COLLIDE *>(core.GetService("coll")))
{
    if (!col)
        throw std::runtime_error("No service: collide");
}

LCOLL::~LCOLL() = default;

bool LCOLL::CollectFace(const CVECTOR *vertices, int32_t count)
{
    auto &query = *collecting;
    if (query.overflow_)
        return false;
    if (count < 3)
        return true;
    if (!vertices || count > 9 || query.faces_.size() >= MaxFaces ||
        !std::all_of(vertices, vertices + count, Bounded))
    {
        query.overflow_ = true;
        return false;
    }
    Face face{};
    face.count = count;
    face.owner = query.collectingOwner_;
    std::copy_n(vertices, count, face.vertices.begin());
    query.faces_.push_back(face);
    return true;
}

int32_t LCOLL::SetBox(const CVECTOR &size, const CMatrix &transform, bool testOnly)
{
    return CollectBox(size, transform, testOnly, false);
}

int32_t LCOLL::CollectBox(const CVECTOR &size, const CMatrix &transform, bool testOnly, bool trackOwner)
{
    faces_.clear();
    collectingOwner_ = invalid_entity;
    cursor_ = 0;
    overflow_ = false;
    const std::array<CVECTOR, 3> axes{transform.Vx(), transform.Vy(), transform.Vz()};
    const auto center = transform.Pos();
    if (layerIndex_ >= LayerCount || !Bounded(center) || !Bounded(size) ||
        size.x <= 0.0f || size.y <= 0.0f || size.z <= 0.0f || !UnitAxes(axes, transform))
        return -1;

    // Keep tolerance local to this API; do not change legacy BSP clipping
    // globally just to accept an authored surface on this query's boundary.
    const auto slop = static_cast<float>(ContactSlop);
    const CVECTOR padded(size.x + slop, size.y + slop, size.z + slop);
    const std::array<float, 3> extents{padded.x, padded.y, padded.z};
    std::array<PLANE, 6> planes{};
    for (size_t i = 0; i < axes.size(); ++i)
    {
        const auto axis = axes[i];
        const auto projection = center | axis;
        planes[2 * i] = {axis.x, axis.y, axis.z, projection + extents[i]};
        planes[2 * i + 1] = {-axis.x, -axis.y, -axis.z, -projection + extents[i]};
    }

    const auto radius = std::sqrt(padded | padded);
    const auto &entities = core.GetEntityIds(layerIndex_);
    if (testOnly)
        return col->Clip(entities, planes.data(), static_cast<int32_t>(planes.size()),
                         center, radius, nullptr, nullptr, 0) ? 1 : 0;

    CollectScope sink(this);
    if (trackOwner)
    {
        // Bind metadata before the actual geometric callback. The legacy
        // service's global GetObjectID is intentionally neither read nor set.
        for (const auto owner : entities)
        {
            if (owner == invalid_entity)
                continue;
            auto *object = dynamic_cast<COLLISION_OBJECT *>(core.GetEntityPointer(owner));
            if (!object)
                continue;
            collectingOwner_ = owner;
            object->Clip(planes.data(), static_cast<int32_t>(planes.size()), center, radius, CollectFace);
            if (overflow_)
                break;
        }
        collectingOwner_ = invalid_entity;
    }
    else
        col->Clip(entities, planes.data(), static_cast<int32_t>(planes.size()),
                  center, radius, CollectFace, nullptr, 0);
    // Do not return an arbitrary partial query if the bounded sink filled up.
    if (overflow_)
    {
        faces_.clear();
        return -1;
    }
    return static_cast<int32_t>(faces_.size());
}

const CVECTOR *LCOLL::GetFace(int32_t &numVertices)
{
    numVertices = 0;
    if (cursor_ >= faces_.size())
        return nullptr;
    const auto &face = faces_[cursor_++];
    numVertices = face.count;
    return face.vertices.data();
}

float LCOLL::Trace(const CVECTOR &src, const CVECTOR &dst)
{
    if (!Bounded(src) || !Bounded(dst))
        return Miss;
    const DVECTOR start(src.x, src.y, src.z);
    const auto delta = DVECTOR(dst.x, dst.y, dst.z) - start;
    const auto length = std::sqrt(delta | delta);
    if (!(length > 0))
        return Miss;
    double nearest = Miss;
    for (const auto &face : faces_)
        for (auto i = 1; i + 1 < face.count; ++i)
            nearest = std::min(nearest, TriangleHit(start, delta, length, face.vertices[0], face.vertices[i],
                                                   face.vertices[i + 1]));
    return static_cast<float>(nearest);
}

LocalContact LCOLL::Contact(const CVECTOR &halfExtents, const CMatrix &box, const CVECTOR &src, const CVECTOR &dst)
{
    if (!Bounded(src) || !Bounded(dst))
        return {};
    const DVECTOR start(src.x, src.y, src.z);
    const auto delta = DVECTOR(dst.x, dst.y, dst.z) - start;
    const auto length = std::sqrt(delta | delta);
    if (!(length > 0) || CollectBox(halfExtents, box, false, true) < 0)
        return {};

    double nearest = Miss;
    entid_t owner = invalid_entity;
    for (const auto &face : faces_)
        for (auto i = 1; i + 1 < face.count; ++i)
        {
            const auto t = TriangleHit(start, delta, length, face.vertices[0], face.vertices[i],
                                       face.vertices[i + 1]);
            // Compare unrounded distances. Equal hits use a stable full-width ID tie-breaker.
            if (t != Miss && (t < nearest || (t == nearest && face.owner < owner)))
            {
                nearest = t;
                owner = face.owner;
            }
        }
    if (owner == invalid_entity)
        return {LocalContactStatus::miss, invalid_entity, Miss};
    return {LocalContactStatus::hit, owner, static_cast<float>(nearest)};
}

LocalContact QueryLocalContact(layer_index_t layer, const CVECTOR &halfExtents, const CMatrix &box,
                               const CVECTOR &src, const CVECTOR &dst)
{
    if (layer >= LayerCount || !core.GetService("coll"))
        return {};
    LCOLL query(layer);
    return query.Contact(halfExtents, box, src, dst);
}
