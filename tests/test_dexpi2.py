"""DEXPI 2.x (generic object model) reader."""
import os
import pytest
from autoplant.io_any import load_any
from autoplant.io_dexpi import load_dexpi
from autoplant.pipeline import build_model

XML = """<Model name="mini" uri="http://x"><Import prefix="Plant" source="https://data.dexpi.org/models/2.0.1/Plant.xml"/>
<Object type="Core/EngineeringModel"><Components property="ConceptualModel"><Object id="PM" type="Plant/PlantModel">
 <Components property="Equipment">
  <Object id="Tank1" type="Plant/ProcessEquipment.Tank"><Data property="TagName"><String>T-100</String></Data>
    <Components property="Nozzles"><Object id="TN1" type="Plant/ProcessEquipment.ProcessNozzle"><Data property="SubTagName"><String>N1</String></Data></Object>
                                   <Object id="TN2" type="Plant/ProcessEquipment.ProcessNozzle"><Data property="SubTagName"><String>N2</String></Data></Object></Components></Object>
  <Object id="Pump1" type="Plant/ProcessEquipment.CentrifugalPump"><Data property="TagName"><String>P-100</String></Data>
    <Components property="Chambers"><Object id="Ch" type="Plant/ProcessEquipment.Chamber"/></Components>
    <Components property="Nozzles"><Object id="PN1" type="Plant/ProcessEquipment.ProcessNozzle"><Data property="SubTagName"><String>S</String></Data></Object>
                                   <Object id="PN2" type="Plant/ProcessEquipment.ProcessNozzle"><Data property="SubTagName"><String>D</String></Data></Object></Components></Object>
 </Components>
 <Components property="PipingNetworkSystems">
  <Object id="S1" type="Plant/Piping.PipingNetworkSystem">
   <Data property="LineNumber"><String>1001</String></Data><Data property="FluidCode"><String>CW</String></Data>
   <Data property="NominalDiameterRepresentation"><String>DN 100</String></Data><Data property="NominalDiameterTypeRepresentation"><String>DN</String></Data>
   <Data property="PipingClassCode"><String>A1A</String></Data>
   <Components property="Segments">
    <Object id="Seg1" type="Plant/Piping.PipingNetworkSegment">
     <Components property="Items"><Object id="V1" type="Plant/Piping.BallValve"/></Components>
     <References property="SourceItem" objects="#TN1"/><References property="TargetItem" objects="#V1"/>
    </Object>
    <Object id="Seg2" type="Plant/Piping.PipingNetworkSegment">
     <References property="SourceItem" objects="#V1"/><References property="TargetItem" objects="#PN1"/>
    </Object>
   </Components></Object>
  <Object id="S2" type="Plant/Piping.PipingNetworkSystem">
   <Data property="LineNumber"><String>1002</String></Data>
   <Data property="NominalDiameterRepresentation"><String>DN 80</String></Data><Data property="NominalDiameterTypeRepresentation"><String>DN</String></Data>
   <Components property="Segments"><Object id="Seg3" type="Plant/Piping.PipingNetworkSegment">
     <References property="SourceItem" objects="#PN2"/><References property="TargetItem" objects="#TN2"/></Object></Components></Object>
 </Components></Object></Components></Object></Model>"""


def test_minimal_dexpi2_model(tmp_path):
    p = tmp_path / "m.xml"
    p.write_text(XML)
    prj = load_dexpi(str(p))
    assert {e.id: e.kind for e in prj.equipment} == {"T-100": "tank", "P-100": "pump"}
    assert len(next(e for e in prj.equipment if e.id == "P-100").nozzles) == 2                 # the chamber inside the pump is not equipment
    ln = {l.id: l for l in prj.lines}
    a, b = ln["1001"], ln["1002"]
    assert (a.from_, a.to, a.nps, a.spec, a.service, a.valves) == ("T-100.N1", "P-100.S", 4.0, "A1A", "CW", ["ball"])      # flow: tank -> pump, DN100 = NPS 4
    assert (b.from_, b.to, b.nps) == ("P-100.D", "T-100.N2", 3.0)                                                          # flow direction taken from the file
    std, routes, rep = build_model(prj)
    assert rep.errors == 0 and all(r.status == "routed" for r in routes.values())
    prj2, r = load_any("m.xml", XML.encode())
    assert len(prj2.lines) == 2


def test_dexpi2_without_equipment_is_rejected(tmp_path):
    p = tmp_path / "e.xml"
    p.write_text('<Model name="x"><Object type="Core/EngineeringModel"/></Model>')
    with pytest.raises(ValueError, match="No equipment"):
        load_dexpi(str(p))


@pytest.mark.skipif(not os.environ.get("DEXPI2_REFERENCE_PID"), reason="set DEXPI2_REFERENCE_PID to the DEXPI 2.0.1 reference_pid.xml to run")
def test_reference_pid_from_the_dexpi_specification():
    prj = load_dexpi(os.environ["DEXPI2_REFERENCE_PID"])
    assert {e.id for e in prj.equipment} == {"H1007", "H1008", "P4711", "P4712", "T4750"}
    assert len(prj.lines) >= 10 and sum(len(l.valves) for l in prj.lines) >= 10
    std, routes, rep = build_model(prj)
    assert rep.errors == 0 and all(r.status == "routed" for r in routes.values())
