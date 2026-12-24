<?php
/** Explicit native model toggle of the exact six staged objects. No reload. */
use OPNsense\Core\Config;
use OPNsense\TrafficShaper\TrafficShaper;

// Some OPNsense PHP CLI builds omit ext-posix. Never use the script owner
// as the caller identity. Run a fixed executable without a shell or PATH.
function asqmRootCli(): bool {
    if (PHP_SAPI !== 'cli') {
        return false;
    }
    if (function_exists('posix_geteuid')) {
        return posix_geteuid() === 0;
    }
    if (!function_exists('proc_open') || !function_exists('proc_close')) {
        return false;
    }
    $process = @proc_open(['/usr/bin/id', '-u'], [
        0 => ['file', '/dev/null', 'r'], 1 => ['pipe', 'w'],
        2 => ['file', '/dev/null', 'w']
    ], $pipes, '/', ['LC_ALL' => 'C']);
    if (!is_resource($process)) {
        return false;
    }
    $uid = stream_get_contents($pipes[1], 32);
    fclose($pipes[1]);
    return proc_close($process) === 0 && $uid === "0\n";
}

if ($argc === 2 && $argv[1] === '--check-root') {
    exit(asqmRootCli() ? 0 : 1);
}
if ($argc !== 1 || !asqmRootCli()) {
    exit(1);
}
try {
    $input = stream_get_contents(STDIN, 16385);
    if ($input === false || strlen($input) > 16384) {
        throw new RuntimeException('Invalid request');
    }
    $spec = json_decode($input, true, 16, JSON_THROW_ON_ERROR);
    if (!is_array($spec) || count($spec) !== 4 || ($spec['schema'] ?? null) !== 1 ||
        !in_array($spec['action'] ?? null, ['enable', 'disable'], true) ||
        !is_string($spec['config_sha256'] ?? null) || !preg_match('/^[0-9a-f]{64}$/D', $spec['config_sha256'])) {
        throw new RuntimeException('Invalid plan');
    }
    $binding = $spec['binding'] ?? null;
    if (!is_array($binding) || ($binding['schema'] ?? null) !== 1 || count($binding['pairs'] ?? []) !== 2) {
        throw new RuntimeException('Invalid binding');
    }
    $enable = $spec['action'] === 'enable';
    $before = $enable ? '0' : '1';
    $after = $enable ? '1' : '0';
    $wanted = ['pipes' => [], 'queues' => [], 'rules' => []];
    $all = [];
    foreach (['down', 'up'] as $i => $direction) {
        $pair = $binding['pairs'][$i];
        if (($pair['direction'] ?? null) !== $direction ||
            !is_string($pair['logical_interface'] ?? null) || !preg_match('/^[A-Za-z0-9_]{1,32}$/D', $pair['logical_interface'])) {
            throw new RuntimeException('Invalid direction');
        }
        foreach (['pipes'=>'pipe_uuid', 'queues'=>'queue_uuid', 'rules'=>'rule_uuid'] as $type=>$key) {
            $uuid = $pair[$key] ?? null;
            if (!is_string($uuid) || !preg_match('/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/D', $uuid) || isset($all[$uuid])) {
                throw new RuntimeException('Invalid UUID');
            }
            $all[$uuid] = true;
            $wanted[$type][$uuid] = $pair;
        }
    }
    require_once '/usr/local/opnsense/mvc/script/load_phalcon.php';
    $schema = simplexml_load_file('/usr/local/opnsense/mvc/app/models/OPNsense/TrafficShaper/TrafficShaper.xml', 'SimpleXMLElement', LIBXML_NONET);
    if ($schema === false || (string)$schema->version !== '1.0.3') {
        throw new RuntimeException('Unsupported model');
    }
    $config = Config::getInstance();
    $config->lock();
    try {
        if (!hash_equals($spec['config_sha256'], hash_file('sha256', '/conf/config.xml'))) {
            throw new RuntimeException('Configuration changed');
        }
        $model = new TrafficShaper();
        $nodes = [];
        foreach (['pipes'=>$model->pipes->pipe, 'queues'=>$model->queues->queue, 'rules'=>$model->rules->rule] as $type=>$collection) {
            $count = 0;
            foreach ($collection->iterateItems() as $node) {
                $uuid = (string)$node->getAttribute('uuid');
                if (!isset($wanted[$type][$uuid]) || (string)$node->enabled !== $before || (string)$node->origin !== 'AdaptiveSQM') {
                    throw new RuntimeException('Unexpected object');
                }
                $pair = $wanted[$type][$uuid];
                if ($type === 'queues' && (string)$node->pipe !== $pair['pipe_uuid']) {
                    throw new RuntimeException('Changed queue target');
                }
                if ($type === 'rules' && ((string)$node->target !== $pair['queue_uuid'] || (string)$node->interface !== $pair['logical_interface'])) {
                    throw new RuntimeException('Changed rule target');
                }
                $nodes[] = $node;
                ++$count;
            }
            if ($count !== 2) {
                throw new RuntimeException('Unexpected object count');
            }
        }
        foreach ($nodes as $node) {
            $node->setNodes(['enabled'=>$after]);
            if ((string)$node->enabled !== $after) {
                throw new RuntimeException('Toggle failed');
            }
        }
        if (count($model->performValidation(true)) !== 0 || !$model->serializeToConfig(true)) {
            throw new RuntimeException('Validation failed');
        }
        $config->save(['description'=>'AdaptiveSQM: toggle staged shaper'], true);
        echo json_encode(['status'=>'saved'], JSON_THROW_ON_ERROR), PHP_EOL;
    } finally {
        $config->unlock();
    }
} catch (Throwable $e) {
    fwrite(STDERR, "AdaptiveSQM toggle refused or uncertain; inspect configuration and receipt.\n");
    exit(1);
}
