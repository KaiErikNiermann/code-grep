#include "common.hlsli"

struct VS_INPUT
{
    float4 Position : POSITION0;
};

float GetTerrainHeight(float2 uv)
{
    return uv.x * 0.5;
}

float4 main(VS_INPUT input) : SV_TARGET
{
    float h = GetTerrainHeight(input.Position.xy);
    return float4(h, h, h, 1.0);
}
