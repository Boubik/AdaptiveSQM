<?php
namespace OPNsense\AdaptiveSQM\Api;

use OPNsense\Base\ApiControllerBase;
use OPNsense\Core\Backend;

class ManagementController extends ApiControllerBase
{
    private function invoke($action, $params = [])
    {
        // The platform authenticates and checks endpoint ACLs/CSRF before dispatch.
        // Also honor OPNsense's explicit global read-only configuration privilege.
        if ($action !== 'settings_get') {
            $this->throwReadOnly();
        }
        try {
            $data = json_decode((new Backend())->configdpRun('adaptivesqm ' . $action, $params, false, 110), true, 16, JSON_THROW_ON_ERROR);
            return is_array($data) && isset($data['status']) ? $data : ['status'=>'failed','message'=>'Backend unavailable'];
        } catch (\Throwable $e) {
            return ['status'=>'failed','message'=>'Backend unavailable; check CLI status before retrying'];
        }
    }

    public function getAction()
    {
        return $this->request->isGet() ? $this->invoke('settings_get') : ['status'=>'failed'];
    }

    public function saveAction()
    {
        if (!$this->request->isPost()) {
            return ['status'=>'failed'];
        }
        if (strlen($this->request->getRawBody()) > 4096) {
            return ['status'=>'failed','message'=>'Request too large'];
        }
        $body = $this->request->getJsonRawBody(true);
        if (!is_array($body)) {
            return ['status'=>'failed','message'=>'Invalid JSON request'];
        }
        $json = json_encode($body);
        if ($json === false) {
            return ['status'=>'failed','message'=>'Invalid JSON request'];
        }
        $encoded = base64_encode($json);
        if (strlen($encoded) > 4096) {
            return ['status'=>'failed','message'=>'Request too large'];
        }
        return $this->invoke('settings_save', [$encoded]);
    }

    public function startAction()
    {
        return $this->request->isPost() ? $this->invoke('service_start') : ['status'=>'failed'];
    }

    public function stopAction()
    {
        return $this->request->isPost() ? $this->invoke('service_stop') : ['status'=>'failed'];
    }

    public function restartAction()
    {
        return $this->request->isPost() ? $this->invoke('service_restart') : ['status'=>'failed'];
    }
}
