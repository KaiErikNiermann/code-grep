#pragma once

namespace RE
{
	// From CommonLibSSE-NG include/RE/A/ActorState.h, trimmed.
	enum class ACTOR_LIFE_STATE : std::uint32_t
	{
		kAlive = 0,
		kDying = 1,
		kDead = 2
	};

	enum class ATTACK_STATE_ENUM : std::uint32_t
	{
		kNone = 0,
		kDraw = 1
	};

	struct ActorState
	{
		ACTOR_LIFE_STATE GetLifeState() const;
	};
}
