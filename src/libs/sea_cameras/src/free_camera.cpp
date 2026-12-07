#include "free_camera.h"
#include "save_load.h"
#include "collide.h"
#include "fs.h"
#include "shared/sea_ai/script_defines.h"

#include <array>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <limits>
#include <locale>
#include <sstream>

#define SENSITIVITY 0.0015f
#define FOV 1.285f

namespace
{
constexpr char DemoPoseFile[] = "WindsBayDemoCamera.state";
constexpr char DemoPoseHeader[] = "WINDSBAY_DEMO_CAMERA_1";
constexpr float DemoPoseLimit = 1000000.0f;
constexpr float DemoOffsetLimit = 1000.0f;

enum DemoPoseStatus : uint64_t
{
    DemoPoseApplied = 1,
    DemoPoseMissing = 2,
    DemoPoseRejected = 3,
};

bool IsBounded(const CVECTOR &vector, float limit)
{
    return std::abs(vector.x) <= limit && std::abs(vector.y) <= limit && std::abs(vector.z) <= limit;
}

DemoPoseStatus ReadDemoPose(CVECTOR &position, CVECTOR &angles)
{
    const auto path = fs::GetSaveDataPath() / DemoPoseFile;
    std::error_code error;
    const auto status = fs::symlink_status(path, error);
    if (status.type() == fs::file_type::not_found)
        return DemoPoseMissing;
    if (error || !fs::is_regular_file(status))
        return DemoPoseRejected;

    std::ifstream file(path, std::ios::binary);
    std::array<char, 256> bytes{};
    file.read(bytes.data(), bytes.size());
    if (!file.eof() || file.bad())
        return DemoPoseRejected;

    std::istringstream input(std::string(bytes.data(), static_cast<size_t>(file.gcount())));
    input.imbue(std::locale::classic());
    std::string header;
    if (!(input >> header >> position.x >> position.y >> position.z >> angles.x >> angles.y >> angles.z) ||
        header != DemoPoseHeader || !IsBounded(position, DemoPoseLimit) || !IsBounded(angles, DemoPoseLimit))
        return DemoPoseRejected;

    input >> std::ws;
    return input.eof() ? DemoPoseApplied : DemoPoseRejected;
}

bool WriteDemoPose(const CVECTOR &position, const CVECTOR &angles)
{
    if (!IsBounded(position, DemoPoseLimit) || !IsBounded(angles, DemoPoseLimit))
        return false;

    const auto directory = fs::GetSaveDataPath();
    const auto stamp = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    std::error_code error;
    fs::path staging;
    for (unsigned suffix = 0;; ++suffix)
    {
        staging = directory / (std::string(DemoPoseFile) + "." + stamp + "." + std::to_string(suffix) + ".tmp");
        if (fs::create_directory(staging, error))
            break;
        if (error)
            return false;
    }

    // Reserve a directory per write, then publish the complete file with a same-volume rename.
    const auto temporary = staging / DemoPoseFile;
    std::ofstream file(temporary, std::ios::binary);
    file.imbue(std::locale::classic());
    file << DemoPoseHeader << '\n'
         << std::setprecision(std::numeric_limits<float>::max_digits10)
         << position.x << ' ' << position.y << ' ' << position.z << '\n'
         << angles.x << ' ' << angles.y << ' ' << angles.z << '\n';
    file.close();
    if (file)
        fs::rename(temporary, directory / DemoPoseFile, error);
    const bool saved = file && !error;

    if (!saved)
        fs::remove(temporary, error);
    fs::remove(staging, error);
    return saved;
}
} // namespace

entid_t sphere;
COLLIDE *pCollide;

FREE_CAMERA::FREE_CAMERA()
{
    SetOn(false);
    SetActive(false);

    pIslandBase = nullptr;
    pRS = nullptr;
    vPos.z = 250.0f;
    vPos.y = 3.0f;
    fFov = FOV;

    iLockX = 0;
    iLockY = 0;

    fCameraOnEarthHeight = 3.0f;
    bCameraOnEarth = false;
}

FREE_CAMERA::~FREE_CAMERA()
{
}

bool FREE_CAMERA::Init()
{
    // GUARD(FREE_CAMERA::FREE_CAMERA())
    // core.LayerCreate("realize",true,false);
    // core.AddToLayer("system_messages",GetId(),1);
    SetDevice();
    // UNGUARD
    return true;
}

uint64_t FREE_CAMERA::ProcessMessage(MESSAGE &message)
{
    if (!isOn())
        return 0;

    switch (message.Long())
    {
    case AI_FREE_CAMERA_LOAD_DEMO_POSE: {
        CVECTOR position, angles;
        const auto status = ReadDemoPose(position, angles);
        if (status != DemoPoseApplied)
            return status;

        CVECTOR openingPosition, openingAngles;
        float perspective;
        pRS->GetCamera(openingPosition, openingAngles, perspective);
        if (!pRS->SetCamera(position, angles))
            return DemoPoseRejected;
        if (!hasResetPose)
        {
            resetPosition = openingPosition;
            resetAngles = openingAngles;
            hasResetPose = true;
        }
        return DemoPoseApplied;
    }
    case AI_FREE_CAMERA_SAVE_DEMO_POSE: {
        CVECTOR position, angles;
        float perspective;
        pRS->GetCamera(position, angles, perspective);
        return WriteDemoPose(position, angles);
    }
    case AI_FREE_CAMERA_OFFSET_DEMO_POSE: {
        CVECTOR offset;
        offset.x = message.Float();
        offset.y = message.Float();
        offset.z = message.Float();
        if (!IsBounded(offset, DemoOffsetLimit))
            return 0;

        CVECTOR position, angles;
        float perspective;
        pRS->GetCamera(position, angles, perspective);
        position += offset;
        return IsBounded(position, DemoPoseLimit) && pRS->SetCamera(position, angles);
    }
    case AI_FREE_CAMERA_RESET_POSE:
        return ResetPose();
    default:
        return 0;
    }
}

void FREE_CAMERA::SetDevice()
{
    pRS = static_cast<VDX9RENDER *>(core.GetService("dx9render"));
    Assert(pRS);
    pCollide = static_cast<COLLIDE *>(core.GetService("COLL"));
    Assert(pCollide);

    /*core.CreateEntity(&sphere,"modelr");
    core.Send_Message(sphere,"ls",MSG_MODEL_LOAD_GEO,"mirror");
    core.AddToLayer(realize,sphere,10000);*/
}

bool FREE_CAMERA::CreateState(ENTITY_STATE_GEN *state_gen) const
{
    state_gen->SetState("vv", sizeof(vPos), vPos, sizeof(vAng), vAng);
    return true;
}

bool FREE_CAMERA::LoadState(ENTITY_STATE *state)
{
    SetDevice();
    state->Struct(sizeof(vPos), (char *)&vPos);
    state->Struct(sizeof(vAng), (char *)&vAng);
    return true;
}

void FREE_CAMERA::Execute(uint32_t Delta_Time)
{
    if (!isOn())
    {
        hasResetPose = false;
        return;
    }

    SetPerspective(AttributesPointer->GetAttributeAsFloat("Perspective"));
    
    float persp;
    pRS->GetCamera(vPos, vAng, persp);
    if (!hasResetPose)
    {
        resetPosition = vPos;
        resetAngles = vAng;
        hasResetPose = true;
    }

    if (!pIslandBase)
        pIslandBase = static_cast<ISLAND_BASE *>(core.GetEntityPointer(core.GetEntityId("island")));

    Move(core.GetDeltaTime());
}

bool FREE_CAMERA::ResetPose()
{
    if (!hasResetPose)
        return false;
    vPos = resetPosition;
    vAng = resetAngles;
    return pRS->SetCamera(vPos, vAng, GetPerspective());
}

void FREE_CAMERA::Move(uint32_t DeltaTime)
{
    if (!isActive())
        return;

    // POINT pnt;
    // GetCursorPos(&pnt);
    // if(pnt.x != iLockX || pnt.y != iLockY)
    CONTROL_STATE cs;

    if (core.Controls->GetControlState("FreeCamera_Reset", cs) && cs.state == CST_ACTIVATED)
    {
        ResetPose();
        return;
    }

    {
        core.Controls->GetControlState("FreeCamera_Turn_H", cs);
        vAng.y += SENSITIVITY * static_cast<float>(cs.fValue);
        core.Controls->GetControlState("FreeCamera_Turn_V", cs);
        vAng.x += SENSITIVITY * static_cast<float>(cs.fValue);
        // SetCursorPos(iLockX,iLockY);
    }
    if (bCameraOnEarth && pIslandBase)
    {
        pIslandBase->GetDepth(vPos.x, vPos.z, &vPos.y);
        vPos.y += fCameraOnEarthHeight;
    }
    const auto pressed = [](const char *name) {
        CONTROL_STATE state{};
        return static_cast<int>(core.Controls->GetControlState(name, state) &&
                                (state.state == CST_ACTIVE || state.state == CST_ACTIVATED));
    };
    const int forward = pressed("FreeCamera_Forward") - pressed("FreeCamera_Backward");
    const int side = pressed("FreeCamera_Right") - pressed("FreeCamera_Left");
    if (forward != 0 || side != 0)
    {
        const auto yawCos = cosf(vAng.y);
        const auto yawSin = sinf(vAng.y);
        const auto pitchCos = cosf(vAng.x);
        const auto pitchSin = sinf(vAng.x);
        float speed = 5.0f * 0.001f * static_cast<float>(DeltaTime);
        if (core.Controls->GetAsyncKeyState(VK_SHIFT))
            speed *= 4.0f;
        if (core.Controls->GetAsyncKeyState(VK_CONTROL))
            speed *= 8.0f;
        if (forward != 0 && side != 0)
            speed *= 0.70710678f; // 1 / sqrt(2), since the camera movement axes are perpendicular.

        const CVECTOR forwardAxis(yawSin * pitchCos, -pitchSin, yawCos * pitchCos);
        const CVECTOR sideAxis(yawCos, 0.0f, -yawSin);
        vPos += (forwardAxis * static_cast<float>(forward) + sideAxis * static_cast<float>(side)) * speed;
    }

    /*if (core.Controls->GetAsyncKeyState(VK_LBUTTON))    vPos += speed*CVECTOR(s0*c1, -s1, c0*c1);
    if (core.Controls->GetAsyncKeyState(VK_RBUTTON))    vPos -= speed*CVECTOR(s0*c1, -s1, c0*c1);
    if(core.Controls->GetAsyncKeyState('I'))    vPos += speed*CVECTOR(0.0f, 0.1f , 0.0f);
    if(core.Controls->GetAsyncKeyState('K'))    vPos += speed*CVECTOR(0.0f, -0.1f, 0.0f);*/

    // vPos = CVECTOR(0.0f, 20.0f, 0.0f);

    pRS->SetCamera(vPos, vAng, GetPerspective());

    /*CVECTOR vRes;
    CVECTOR vDst = vPos + 2000.0f*CVECTOR(s0*c1, -s1, c0*c1);

    walker_tpVW = core.LayerGetWalker("sun_trace");
    float fRes = pCollide->Trace(*pVW,vPos,vDst,nullptr,0);
    if (fRes > 1.0f) vRes = vDst;
    else
    {
      vRes = vPos + fRes * (vDst - vPos);
      entid_t ent = pCollide->GetObjectID();
      MODELR *pEntity = (MODELR*)core.GetEntityPointer(ent);
    }


    MODEL* pModel = (MODEL*)core.GetEntityPointer(sphere);
    pModel->mtx.BuildPosition(vRes.x,vRes.y,vRes.z);
    delete pVW;*/
}

void FREE_CAMERA::Save(CSaveLoad *pSL)
{
    pSL->SaveVector(vPos);
    pSL->SaveVector(vAng);
    pSL->SaveFloat(fFov);
    pSL->SaveLong(iLockX);
    pSL->SaveLong(iLockY);

    pSL->SaveDword(bCameraOnEarth);
    pSL->SaveFloat(fCameraOnEarthHeight);
}

void FREE_CAMERA::Load(CSaveLoad *pSL)
{
    vPos = pSL->LoadVector();
    vAng = pSL->LoadVector();
    fFov = pSL->LoadFloat();
    iLockX = pSL->LoadLong();
    iLockY = pSL->LoadLong();

    bCameraOnEarth = pSL->LoadDword() != 0;
    fCameraOnEarthHeight = pSL->LoadFloat();
}
