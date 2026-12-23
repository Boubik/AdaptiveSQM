<?php
namespace OPNsense\AdaptiveSQM\Api;

use OPNsense\Base\ApiControllerBase;
use OPNsense\Core\Backend;

class OverviewController extends ApiControllerBase
{
    public function getAction()
    {
        if (!$this->request->isGet()) {
            return ['status' => 'failed'];
        }
        $actions = ['live'=>'adaptivesqm overview_live', 'recent'=>'adaptivesqm overview', 'day'=>'adaptivesqm overview_day',
            'week'=>'adaptivesqm overview_week', 'month'=>'adaptivesqm overview_month'];
        $range = $this->request->getQuery('range', null, 'recent');
        if (!is_string($range) || !isset($actions[$range])) {
            return ['status'=>'failed'];
        }
        try {
            $data = json_decode((new Backend())->configdRun($actions[$range]), true, 16, JSON_THROW_ON_ERROR);
            if (!is_array($data) || ($data['schema'] ?? null) !== 1 ||
                !is_bool($data['available'] ?? null) || !is_array($data['history'] ?? null)) {
                return ['status' => 'unavailable'];
            }
            return ['status' => 'ok', 'overview' => $data];
        } catch (\Throwable $e) {
            return ['status' => 'unavailable'];
        }
    }
}
