<?php
namespace OPNsense\AdaptiveSQM;

class IndexController extends \OPNsense\Base\IndexController
{
    public function indexAction()
    {
        $this->view->pick('OPNsense/AdaptiveSQM/index');
    }
}
