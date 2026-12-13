<?php
namespace OPNsense\AdaptiveSQM;

class IndexController extends \OPNsense\Base\IndexController
{
    public function diagnosticsAction()
    {
        $this->view->pick('OPNsense/AdaptiveSQM/diagnostics');
    }

    public function logsAction()
    {
        $this->view->pick('OPNsense/AdaptiveSQM/logs');
    }

    public function settingsAction()
    {
        $this->view->pick('OPNsense/AdaptiveSQM/settings');
    }

    public function indexAction()
    {
        $this->view->pick('OPNsense/AdaptiveSQM/index');
    }
}
