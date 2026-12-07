// The vertex diffuse colors contain the baked directional illumination of the quay.
technique WindsBayQuay
{
    pass Opaque
    {
        ZEnable = true;
        ZWriteEnable = true;
        CullMode = none;
        Lighting = false;
        FogEnable = false;
        AlphaBlendEnable = false;
        AlphaTestEnable = false;
        ColorOp[0] = SelectArg1;
        ColorArg1[0] = diffuse;
        ColorOp[1] = disable;
    }
}
