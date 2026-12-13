<?php
namespace OPNsense\AdaptiveSQM\Api;

use OPNsense\Base\ApiControllerBase;
use OPNsense\Core\Backend;

class DiagnosticsController extends ApiControllerBase
{
    private function read($action)
    {
        if (!$this->request->isGet()) {
            return ['schema'=>1, 'available'=>false];
        }
        try {
            $data = json_decode((new Backend())->configdRun('adaptivesqm ' . $action, false, 35), true, 16, JSON_THROW_ON_ERROR);
            if (is_array($data) && ($data['schema'] ?? null) === 1 && is_bool($data['available'] ?? null)) {
                return $data;
            }
        } catch (\Throwable $e) {
        }
        return ['schema'=>1, 'available'=>false];
    }

    public function doctorAction()
    {
        return $this->read('diagnostics_doctor');
    }

    public function setupAction()
    {
        return $this->read('diagnostics_setup');
    }

    public function eventsAction()
    {
        return $this->read('diagnostics_events');
    }
}
