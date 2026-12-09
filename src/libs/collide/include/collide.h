#pragma once

#include "c_vector.h"

#include "entity.h"
#include "object.h"
#include "service.h"
#include "types3d.h"
#include "vma.hpp"

enum class LocalContactStatus : uint8_t { unavailable, miss, hit };

struct LocalContact
{
    LocalContactStatus status = LocalContactStatus::unavailable;
    entid_t owner = invalid_entity;
    float fraction = 2.0f;
};

// One engine-thread query against current layer membership and world-space BSP.
// A hit contains the full-width owner and matching fraction; a miss/failed
// query never carries a prior owner. Do not retain as an ownership lease.
LocalContact QueryLocalContact(layer_index_t layer, const CVECTOR &halfExtents, const CMatrix &box,
                               const CVECTOR &src, const CVECTOR &dst);

class LOCAL_COLLIDE
{
  public:
    virtual ~LOCAL_COLLIDE(){};

    // Clip into the box specified by positive half extents and a rigid transform.
    // Returns a face count, 0 when empty, or -1 for invalid/incomplete queries.
    // Test-only returns 0/1 and does not retain geometry from previous boxes.
    virtual int32_t SetBox(const CVECTOR &boxSize, const CMatrix &transform, bool testOnly = false) = 0;

    // Enumerates the current clipped faces in order. Pointer valid until next SetBox or destruction.
    virtual const CVECTOR *GetFace(int32_t &numVertices) = 0;

    // Nearest two-sided intersection along a finite segment, in [0,1]; 2 means miss.
    virtual float Trace(const CVECTOR &src, const CVECTOR &dst) = 0;
};

class COLLIDE : public SERVICE
{
  public:
    ~COLLIDE() override = default;

    // creates LocalCollide object which must be deleted after use
    virtual LOCAL_COLLIDE *CreateLocalCollide(layer_index_t idx) = 0;

    virtual float Trace(entid_t entity, const CVECTOR &src, const CVECTOR &dst) = 0;

    virtual float Trace(entity_container_cref entities, const CVECTOR &src, const CVECTOR &dst,
                        const entid_t *exclude_list, int32_t exclude_num) = 0;

    virtual bool Clip(entity_container_cref entities, const PLANE *planes, int32_t nplanes, const CVECTOR &center,
                      float radius, ADD_POLYGON_FUNC addpoly, const entid_t *exclude_list, int32_t exclude_num) = 0;

    virtual entid_t GetObjectID() = 0;
};
