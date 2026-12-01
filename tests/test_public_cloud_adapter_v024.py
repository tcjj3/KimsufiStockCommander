from pathlib import Path
import tempfile
import importlib.util
import sys

root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("ksc_cloud_v024",root/"KimsufiStockCommander.py")
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)

raw=[{
  "type":"INSTANCE",
  "models":[{
    "name":"h100-1",
    "locations":[{
      "name":"GRA11","availabilityZones":["eu-west-gra-a","eu-west-gra-b"],
      "regionActivated":True,"quotaStatus":"SUFFICIENT","quotaLimitedBy":[],
      "stockStatus":{"eu-west-gra-a":"AVAILABLE","eu-west-gra-b":"UNAVAILABLE"},
    }],
  },{
    "name":"b3-8",
    "locations":[{
      "name":"WAW1","availabilityZones":[],"regionActivated":False,
      "quotaStatus":"SUFFICIENT","quotaLimitedBy":[],"stockStatus":{},
    }],
  }]
}]
flavors=[
  {"id":"gpu-flavor","name":"h100-1","vcpus":16,"ram":131072,"disk":400,"gpus":1,
   "location":{"region":"GRA11","availabilityZones":["eu-west-gra-a","eu-west-gra-b"]}},
  {"id":"cpu-flavor","name":"b3-8","vcpus":2,"ram":8192,"disk":50,"gpus":0,
   "location":{"region":"WAW1","availabilityZones":[]}},
]
rows=mod.flatten_cloud_instance_availability(raw,flavors,"project-1")
assert len(rows)==3,rows
gpu=[x for x in rows if x["name"]=="h100-1"]
assert gpu[0]["gpus"]==1 and gpu[0]["flavorId"]=="gpu-flavor"
assert {x["status"] for x in gpu}=={"available","unavailable"}
cpu=next(x for x in rows if x["name"]=="b3-8")
assert cpu["status"]=="region_inactive"

blocked=mod._cloud_stock_status("AVAILABLE","INSUFFICIENT",True)
assert blocked=="quota_blocked"

with tempfile.TemporaryDirectory() as td:
    app=Path(td);(app/"ui").mkdir();c=mod.Commander(app,demo=True)
    c.settings["productFamilies"]=["eco","publicCloud"]
    c.settings["cloudProjectService"]="project/with space"
    calls=[]
    def signed(method,path,query=None,body=None,timeout=45):
      calls.append((method,path,query,body))
      assert method=="GET"
      assert "project%2Fwith%20space" in path
      if path.endswith("/reference/productAvailability"):
        assert query=={"type":"INSTANCE"}
        return raw
      if path.endswith("/reference/instance/flavor"):
        return flavors
      raise AssertionError(path)
    c._ovh_signed_json=signed
    result=c.refresh_product_catalogs()
    assert result["errors"]=={},result
    assert len(c.product_catalogs["publicCloud"])==3
    assert all(call[0]=="GET" for call in calls)

html=(root/"ui"/"index.html").read_text(encoding="utf-8")
js=(root/"ui"/"app.js").read_text(encoding="utf-8")
assert 'value="publicCloud"' in html
assert 'id="cloudProjectService"' in html
assert "Public Cloud Compute/GPU" in js
assert "GPU×" in js
print("v0.24 Public Cloud availability read-layer regression: OK")
