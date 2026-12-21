extends Node2D

const PLAYER := preload("res://scenes/player.tscn")


func _ready() -> void:
	add_child(PLAYER.instantiate())
	Save.save_game()


func _physics_process(_delta: float) -> void:
	if Input.is_action_just_pressed("jump"):
		pass
