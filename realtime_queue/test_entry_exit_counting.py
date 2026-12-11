"""Synthetic rule checks for doorway entry/exit counting (not an accuracy test)."""
import unittest

from entry_exit_counting import DoorCounter, GateCounter

# Entry line from (100,100) to (200,100); the arrow points up, so y<100 is inside.
CONFIG={'reference_size':[1000,1000],'boundary':[[.1,.1],[.2,.1]],'entry_direction':[[.15,.15],[.15,.05]],
        'rules':{'forget_track_s':60}}
H=100.


def walk(counter,frames):
    events=[]
    for t,people in frames:events+=counter.update(t,[(i,p,H) for i,p in people])
    return events


class DoorCounterTest(unittest.TestCase):
    def test_track_from_outside_ending_at_door_is_one_entry(self):
        frames=[(i/10,[(1,(150,300-20*i))]) for i in range(10)]   # walks up to y=120
        frames+=[(1+i/10,[]) for i in range(1,25)]                 # then vanishes
        events=walk(DoorCounter(CONFIG),frames)
        self.assertEqual([e['type'] for e in events],['entry'])

    def test_person_standing_at_door_then_hidden_by_neighbour_is_not_counted(self):
        frames=[(i/10,[(1,(150,300-20*i)),(2,(150,330-20*i))]) for i in range(10)]
        frames+=[(1+i/10,[(2,(160,130))]) for i in range(1,25)]   # 1 lost right beside 2
        events=walk(DoorCounter(CONFIG),frames)
        self.assertEqual([e for e in events if e['track_id']==1],[])

    def test_id_switch_at_door_neither_loses_nor_doubles_the_entry(self):
        frames=[(i/10,[(1,(150,300-20*i))]) for i in range(10)]
        frames+=[(1.1,[]),(1.2,[(7,(152,118))]),(1.3,[(7,(152,115))])]
        frames+=[(1.3+i/10,[]) for i in range(1,25)]
        events=walk(DoorCounter(CONFIG),frames)
        self.assertEqual([e['type'] for e in events],['entry'])
        self.assertEqual(events[0]['lineage'],1)

    def test_person_appearing_at_door_and_walking_away_is_one_exit(self):
        frames=[(i/10,[(3,(150,110+25*i))]) for i in range(12)]
        events=walk(DoorCounter(CONFIG),frames)
        self.assertEqual([e['type'] for e in events],['exit'])

    def test_passer_by_far_from_the_door_is_ignored(self):
        frames=[(i/10,[(4,(i*40,400))]) for i in range(25)]
        self.assertEqual(walk(DoorCounter(CONFIG),frames),[])

    def test_gate_counts_only_when_seen_settled_on_both_sides(self):
        frames=[(i/10,[(5,(150,200-10*i))]) for i in range(20)]   # y 200 -> 10
        self.assertEqual([e['type'] for e in walk(GateCounter(CONFIG),frames)],['entry'])


if __name__=='__main__':unittest.main()
