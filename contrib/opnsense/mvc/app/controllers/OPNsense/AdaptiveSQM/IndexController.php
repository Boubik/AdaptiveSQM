<?php
namespace OPNsense\AdaptiveSQM;

class IndexController extends \OPNsense\Base\IndexController
{
    public function settingsAction()
    {
        $this->view->pick('OPNsense/AdaptiveSQM/settings');
    }

    public function indexAction()
    {
        $this->view->pick('OPNsense/AdaptiveSQM/index');
    }
}
