from __future__ import annotations

import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

sys.modules.setdefault("bpy", MagicMock())

from blender_adapter.fcurves import assign_action
from blender_adapter.fcurves import bind_action_slot
from blender_adapter.fcurves import clear_action_assignment


class _FakeSlot:
    def __init__(self, handle: int, name: str = ""):
        self.handle = handle
        self.name = name


class _FakeAnimationData:
    def __init__(self, suitable_slots=None):
        self.action = None
        self.action_slot = None
        self.action_slot_handle = 0
        self.action_suitable_slots = list(suitable_slots or [])


class FCurveHelpersTests(unittest.TestCase):
    def test_assign_action_binds_first_slot_when_available(self):
        action = SimpleNamespace(slots=[_FakeSlot(101, "OBLegacy Slot")])
        animation_data = _FakeAnimationData()

        chosen = assign_action(animation_data, action)

        self.assertIs(animation_data.action, action)
        self.assertIs(chosen, action.slots[0])
        self.assertIs(animation_data.action_slot, action.slots[0])
        self.assertEqual(animation_data.action_slot_handle, 101)

    def test_bind_action_slot_prefers_matching_suitable_slot_handle(self):
        action_slots = [_FakeSlot(101, "Wrong"), _FakeSlot(202, "Right")]
        animation_data = _FakeAnimationData(suitable_slots=[_FakeSlot(202, "Right")])
        animation_data.action = SimpleNamespace(slots=action_slots)

        chosen = bind_action_slot(animation_data)

        self.assertIs(chosen, action_slots[1])
        self.assertIs(animation_data.action_slot, action_slots[1])
        self.assertEqual(animation_data.action_slot_handle, 202)

    def test_clear_action_assignment_resets_slot_state(self):
        slot = _FakeSlot(101, "OBLegacy Slot")
        action = SimpleNamespace(slots=[slot])
        animation_data = _FakeAnimationData()
        assign_action(animation_data, action)

        clear_action_assignment(animation_data, action)

        self.assertIsNone(animation_data.action)
        self.assertIsNone(animation_data.action_slot)
        self.assertEqual(animation_data.action_slot_handle, 0)


if __name__ == "__main__":
    unittest.main()


class _NamedCollection(list):
    def get(self, name):
        return next((item for item in self if item.name == name), None)


class _FakeLayeredFCurves(list):
    def new(self, data_path, index=0):
        fcurve = SimpleNamespace(data_path=data_path, array_index=index, group=None)
        self.append(fcurve)
        return fcurve


class _FakeGroups(_NamedCollection):
    def new(self, name):
        group = SimpleNamespace(name=name)
        self.append(group)
        return group


class _FakeChannelbag:
    def __init__(self, slot):
        self.slot = slot
        self.fcurves = _FakeLayeredFCurves()
        self.groups = _FakeGroups()


class _FakeStrip:
    def __init__(self):
        self.bags = {}

    def channelbag(self, slot, ensure=False):
        if slot.handle not in self.bags and ensure:
            self.bags[slot.handle] = _FakeChannelbag(slot)
        return self.bags.get(slot.handle)


class _FakeStrips(list):
    def new(self, type="KEYFRAME"):
        strip = _FakeStrip()
        self.append(strip)
        return strip


class _FakeLayers(list):
    def new(self, name):
        layer = SimpleNamespace(name=name, strips=_FakeStrips())
        self.append(layer)
        return layer


class _FakeSlots(list):
    def new(self, id_type, name):
        slot = _FakeSlot(len(self) + 1, f"OB{name}")
        slot.id_type = id_type
        self.append(slot)
        return slot


class _FakeLayeredAction:
    """Blender 5.x shape: no Action.fcurves, only slots/layers/strips."""

    def __init__(self, name="Act"):
        self.name = name
        self.slots = _FakeSlots()
        self.layers = _FakeLayers()


class ChannelbagHelpersTests(unittest.TestCase):
    def test_new_fcurve_creates_object_slot_layer_strip_and_group(self):
        from blender_adapter.fcurves import action_fcurves, new_action_fcurve

        action = _FakeLayeredAction("LMT::em057_00::003")
        fcurve = new_action_fcurve(action, 'pose.bones["MhBone_001"].location', index=2, group_name="MhBone_001")

        self.assertEqual(action.slots[0].id_type, "OBJECT")
        self.assertEqual(len(action.layers), 1)
        self.assertEqual(fcurve.array_index, 2)
        self.assertEqual(fcurve.group.name, "MhBone_001")
        self.assertEqual(action_fcurves(action), [fcurve])

    def test_groups_are_reused_and_reads_do_not_create_data(self):
        from blender_adapter.fcurves import action_fcurves, new_action_fcurve

        empty = _FakeLayeredAction()
        self.assertEqual(action_fcurves(empty), [])
        self.assertEqual(len(empty.slots), 0)

        action = _FakeLayeredAction()
        first = new_action_fcurve(action, "location", index=0, group_name="Root")
        second = new_action_fcurve(action, "location", index=1, group_name="Root")
        self.assertIs(first.group, second.group)
        self.assertEqual(len(action.slots), 1)

    def test_remove_and_clear_go_through_the_channelbag(self):
        from blender_adapter.fcurves import action_fcurves, clear_action_fcurves, new_action_fcurve, remove_action_fcurve

        action = _FakeLayeredAction()
        a = new_action_fcurve(action, "location", index=0)
        new_action_fcurve(action, "location", index=1)
        bag = action.layers[0].strips[0].channelbag(action.slots[0])
        bag.fcurves.remove = bag.fcurves.remove  # list.remove
        remove_action_fcurve(action, a)
        self.assertEqual([f.array_index for f in action_fcurves(action)], [1])
        clear_action_fcurves(action)
        self.assertEqual(action_fcurves(action), [])

    def test_flat_actions_without_layers_still_work(self):
        from blender_adapter.fcurves import action_fcurves

        flat = SimpleNamespace(fcurves=["a", "b"])
        self.assertEqual(action_fcurves(flat), ["a", "b"])
        self.assertEqual(action_fcurves(None), [])
