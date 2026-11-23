"""Exercise ideal SN74HC161 state/control behavior using an exported XML pin map."""
from pathlib import Path
import sys
import itertools
import operator
import xml.etree.ElementTree as ET

path = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).with_name("mod7_reference.xml")
xml = ET.parse(path).getroot()
nodes = {}
for n in xml.findall("./nets/net"):
    for p in n.findall("node"):
        pin = (p.get("ref"),int(p.get("pin")))
        if pin in nodes:
            raise ValueError(f"duplicate assignment: {pin}")
        nodes[pin] = n.get("name")

def transition(state,en,rst,clock_from,clock_to):
    values = {}
    def put(r,p,v):
        name=nodes[r,p]
        if name in values and values[name] != v:
            raise ValueError(f"contending values: {name}")
        values[name] = v
    def get(r,p):
        return values[nodes[r,p]]
    for key, val in [(("J1",1),en),(("J1",2),clock_from),(("J1",3),rst),(("J3",1),1),(("J3",2),0)]:
        put(*key,val)
    counter_clock_before = get("U1",2)
    del values[nodes["J1",2]]
    put("J1",2,clock_to)
    for i,p in enumerate([14,13,12,11]):
        put("U1",p,(state>>i)&1)
    for gate,func in [("U2",operator.or_),("U3",operator.and_),("U4",operator.and_),("U5",lambda a,b:1-(a|b))]:
        put(gate,4,func(get(gate,1),get(gate,2)))
    if not get("U1",1):
        return 0
    if counter_clock_before != 0 or get("U1",2) != 1:
        return state
    if not get("U1",9):
        return sum(get("U1",p)<<i for i,p in enumerate((3,4,5,6)))
    return (state+1)%16 if get("U1",7) and get("U1",10) else state

count = 0
for state, en, rst, clk_from, clk_to in itertools.product(range(16),range(2),range(2),range(2),range(2)):
    expected = 0 if not rst else state
    if rst and (clk_from,clk_to)==(0,1):
        expected = 0 if state>=7 else (state+en)%7
    actual=transition(state,en,rst,clk_from,clk_to)
    if actual != expected:
        raise AssertionError(f"{state=}, {en=}, {rst=}, previous clock={clk_from}, current clock={clk_to}: {actual=} != {expected=}")
    count += 1
print(f"PASS {count} ideal Boolean transitions using KiCad-exported XML (all 16 states × EN × RESET_N × 4 clock pairs).")
