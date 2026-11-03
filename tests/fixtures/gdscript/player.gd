@tool
class_name Player
extends CharacterBody3D
## A player, with one of every top-level GDScript declaration.

signal health_changed(old: int, new: int)
signal died

enum State { IDLE, RUNNING, JUMPING }
enum { UNNAMED_A, UNNAMED_B }

const SPEED := 5.0
const WALLS: Array[String] = ["n", "e", "s", "w"]

@export var max_health: int = 100
@onready var mesh: MeshInstance3D = $Mesh
static var instances := 0
var health: int = 100:
	set(value):
		var old := health
		health = value
		health_changed.emit(old, value)
	get:
		return health


func _init() -> void:
	instances += 1


func _ready() -> void:
	var local_helper := func(x: int) -> int: return x * 2
	print(local_helper.call(2))


static func clamp_speed(v: float) -> float:
	return minf(v, SPEED)


func take_damage(amount: int) -> void:
	health -= amount
	if health <= 0:
		died.emit()


class Inventory:
	extends RefCounted

	signal changed
	const MAX_SLOTS := 8
	var items: Array = []

	func add(item) -> bool:
		if items.size() >= MAX_SLOTS:
			return false
		items.append(item)
		changed.emit()
		return true

	class Slot:
		var count := 0
