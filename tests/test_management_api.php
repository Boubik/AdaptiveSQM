<?php
// Exercise the actual API controller against a fake platform boundary.
// Native auth, CSRF and ACL dispatch are deliberately NOT mocked as proof of security.
namespace OPNsense\Base {
    class ApiControllerBase {
        public $request;
        public $readOnly = false;
        protected function throwReadOnly() {
            if ($this->readOnly) {
                throw new \RuntimeException('read-only');
            }
        }
    }
}
namespace OPNsense\Core {
    class Backend {
        public static $calls = [];
        public function configdpRun($action, $args, $check, $timeout) {
            self::$calls[] = [$action,$args];
            return '{"status":"ok"}';
        }
    }
}
namespace {
    require __DIR__.'/../contrib/opnsense/mvc/app/controllers/OPNsense/AdaptiveSQM/Api/ManagementController.php';
    class Request {
        public function __construct(public string $method, public string $body = '{}') {}
        public function isGet() { return $this->method === 'GET'; }
        public function isPost() { return $this->method === 'POST'; }
        public function getRawBody() { return $this->body; }
    }
    function check($condition, $message) {
        if (!$condition) { throw new \RuntimeException($message); }
    }
    $controller = new \OPNsense\AdaptiveSQM\Api\ManagementController();
    foreach (['GET','PUT','DELETE','HEAD'] as $verb) {
        $controller->request = new Request($verb);
        foreach (['saveAction','startAction','stopAction','restartAction'] as $method) {
            check($controller->$method()['status']==='failed', 'Mutation accepted wrong verb');
        }
    }
    check(count(\OPNsense\Core\Backend::$calls)===0,'Wrong verb reached backend');
    $controller->request = new Request('POST','{"settings":{"profile":"performance"}}');
    $controller->readOnly = true;
    foreach (['saveAction','startAction','stopAction','restartAction'] as $method) {
        $denied = false;
        try { $controller->$method(); } catch (\RuntimeException $e) { $denied = $e->getMessage()==='read-only'; }
        check($denied,'Read-only user not denied');
    }
    check(count(\OPNsense\Core\Backend::$calls)===0,'Read-only user reached backend');
    $controller->request = new Request('GET');
    check($controller->getAction()['status']==='ok','Read-only GET failed');
    check(\OPNsense\Core\Backend::$calls[0][0]==='adaptivesqm settings_get','Wrong GET action');
    $controller->readOnly = false;
    foreach (['null','"bad"','{"broken":',str_repeat('x',3073)] as $body) {
        $controller->request = new Request('POST',$body);
        check($controller->saveAction()['status']==='failed','Malformed body accepted');
    }
    check(count(\OPNsense\Core\Backend::$calls)===1,'Invalid body reached backend');
    $raw = '{"settings":{"profile":"a","profile":"b"}}';
    $controller->request = new Request('POST',$raw);
    $controller->saveAction();
    $call = \OPNsense\Core\Backend::$calls[1];
    check($call[0]==='adaptivesqm settings_save','Wrong save action');
    check(base64_decode($call[1][0],true)===$raw,'Raw JSON was not preserved');
    check(preg_match('/^[A-Za-z0-9+\/=]+$/D',$call[1][0])===1,'Unsafe command argument');
    foreach (['start','stop','restart'] as $name) {
        $method = $name.'Action';
        $controller->$method();
        check(end(\OPNsense\Core\Backend::$calls)===['adaptivesqm service_'.$name,[]],'Unexpected action dispatch');
    }
    echo "Management API method, read-only privilege and payload tests passed\n";
}
