#pragma once

#include "collide.h"

#include <array>
#include <vector>

class LCOLL : public LOCAL_COLLIDE
{
    layer_index_t layerIndex_;
    struct Face
    {
        std::array<CVECTOR, 9> vertices;
        int32_t count;
        entid_t owner;
    };
    static bool CollectFace(const CVECTOR *vertices, int32_t count);
    std::vector<Face> faces_;
    size_t cursor_ = 0;
    bool overflow_ = false;
    entid_t collectingOwner_ = invalid_entity;
    int32_t CollectBox(const CVECTOR &boxSize, const CMatrix &transform, bool testOnly, bool trackOwner);
    COLLIDE *col;

  public:
    LCOLL(layer_index_t idx);
    ~LCOLL() override;
    LocalContact Contact(const CVECTOR &halfExtents, const CMatrix &box, const CVECTOR &src, const CVECTOR &dst);
    int32_t SetBox(const CVECTOR &boxSize, const CMatrix &transform, bool testOnly = false) override;
    const CVECTOR *GetFace(int32_t &numVertices) override;
    float Trace(const CVECTOR &src, const CVECTOR &dst) override;
};

class COLL : public COLLIDE
{
  public:
    COLL() = default;
    ~COLL() override = default;
    LOCAL_COLLIDE *CreateLocalCollide(layer_index_t idx) override;
    float Trace(entid_t entity, const CVECTOR &src, const CVECTOR &dst) override;
    float Trace(entity_container_cref entities, const CVECTOR &src, const CVECTOR &dst, const entid_t *exclude_list,
                int32_t exclude_num) override;
    bool Clip(entity_container_cref entities, const PLANE *planes, int32_t nplanes, const CVECTOR &center, float radius,
              ADD_POLYGON_FUNC addpoly, const entid_t *exclude_list, int32_t exclude_num) override;
    entid_t GetObjectID() override;
};


// API_SERVICE_START("collide service")
//    DECLARE_MAIN_SERVICE(COLL)
// API_SERVICE_END(COLL)
