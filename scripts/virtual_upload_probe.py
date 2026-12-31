"""Development only: compare upload probe sizing with unchanged broker checks."""
import json
from unittest.mock import patch
import virtual_capacity as sim


class UploadCandidate(sim.sqm.Controller):
    def finish_probe(self,now,outcome,retry,rollback=True,*,retain_hint=False):
        direction=self.probe['i']
        result=super().finish_probe(now,outcome,retry,rollback,retain_hint=retain_hint)
        if direction==1 and outcome=='no_confirmed_gain':
            # 0.5 of the ordinary 0.5 Mbps step clears the 0.2 Mbps
            # confirmation threshold on this link. Keep retry timing.
            self.increase_scale[1]=max(.5,self.increase_scale[1])
        return result


def compare():
    baseline=sim.run(None,upload=True)
    with patch.object(sim.sqm,'Controller',UploadCandidate):
        candidate=sim.run(None,upload=True)
    return dict(reference=baseline,experimental=candidate)


if __name__=='__main__':
    print(json.dumps(compare()))
