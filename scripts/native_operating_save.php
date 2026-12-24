<?php
/** Source-only, root CLI model adapter for a reviewed stopped promotion. No reload. */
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
    if (!is_array($spec) || count($spec) !== 5 || ($spec['schema'] ?? null) !== 1 ||
        !is_string($spec['config_sha256'] ?? null) || !preg_match('/^[0-9a-f]{64}$/D', $spec['config_sha256'])) {
        throw new RuntimeException('Invalid plan');
    }
    foreach (['before_kbit', 'after_kbit'] as $key) {
        if (!is_array($spec[$key] ?? null) || array_keys($spec[$key]) !== [0,1]) {
            throw new RuntimeException('Invalid rates');
        }
        foreach ($spec[$key] as $rate) {
            if (!is_int($rate) || $rate < 1 || $rate > 2000000 || ($rate >= 1000000 && $rate % 1000 !== 0)) {
                throw new RuntimeException('Invalid rate');
            }
        }
    }
    if ($spec['before_kbit'] === $spec['after_kbit']) {
        throw new RuntimeException('Unchanged rate pair');
    }
    $binding = $spec['binding'] ?? null;
    if (!is_array($binding) || count($binding) !== 2 || ($binding['schema'] ?? null) !== 1 ||
        !is_array($binding['pairs'] ?? null) || array_keys($binding['pairs']) !== [0,1]) {
        throw new RuntimeException('Invalid binding');
    }
    $wanted = ['pipes'=>[], 'queues'=>[], 'rules'=>[]];
    $all = [];
    foreach (['down','up'] as $i=>$direction) {
        $pair = $binding['pairs'][$i];
        if (!is_array($pair) || count($pair) !== 5 || ($pair['direction'] ?? null) !== $direction ||
            !is_string($pair['logical_interface'] ?? null) || !preg_match('/^[A-Za-z0-9_]{1,32}$/D', $pair['logical_interface'])) {
            throw new RuntimeException('Invalid bound direction');
        }
        foreach (['pipes'=>'pipe_uuid','queues'=>'queue_uuid','rules'=>'rule_uuid'] as $type=>$key) {
            $uuid = $pair[$key] ?? null;
            if (!is_string($uuid) || !preg_match('/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/D', $uuid) || isset($all[$uuid])) {
                throw new RuntimeException('Invalid UUID');
            }
            $all[$uuid] = true;
            $wanted[$type][$uuid] = $i;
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
        $pipes = [];
        foreach (['pipes'=>$model->pipes->pipe,'queues'=>$model->queues->queue,'rules'=>$model->rules->rule] as $type=>$collection) {
            $seen = [];
            foreach ($collection->iterateItems() as $node) {
                $uuid = (string)$node->getAttribute('uuid');
                if (!isset($wanted[$type][$uuid]) || isset($seen[$uuid]) || (string)$node->enabled !== '1') {
                    throw new RuntimeException('Unexpected object');
                }
                $seen[$uuid] = true;
                $i = $wanted[$type][$uuid];
                $pair = $binding['pairs'][$i];
                if ($type === 'pipes') {
                    $unit = ['Kbit'=>1,'Mbit'=>1000,'Gbit'=>1000000][(string)$node->bandwidthMetric] ?? null;
                    $value = (string)$node->bandwidth;
                    if ($unit === null || !preg_match('/^[0-9]{1,7}(?:\.[0-9]{1,6})?$/D', $value) ||
                        abs((float)$value * $unit - $spec['before_kbit'][$i]) > 0.000001 ||
                        (string)$node->scheduler !== 'fq_codel' || (string)$node->mask !== 'none') {
                        throw new RuntimeException('Changed pipe');
                    }
                    $pipes[$i] = $node;
                } elseif ($type === 'queues' && (string)$node->pipe !== $pair['pipe_uuid']) {
                    throw new RuntimeException('Changed queue target');
                } elseif ($type === 'rules' && ((string)$node->target !== $pair['queue_uuid'] ||
                    (string)$node->interface !== $pair['logical_interface'] ||
                    (string)$node->direction !== ($i === 0 ? 'in' : 'out'))) {
                    throw new RuntimeException('Changed rule target');
                }
            }
            if (count($seen) !== 2) {
                throw new RuntimeException('Only exclusive shaper pair is supported');
            }
        }
        foreach ($pipes as $i=>$pipe) {
            if ($spec['before_kbit'][$i] !== $spec['after_kbit'][$i]) {
                $pipe->setNodes(['bandwidth'=>(string)$spec['after_kbit'][$i],'bandwidthMetric'=>'Kbit']);
                if ((string)$pipe->bandwidth !== (string)$spec['after_kbit'][$i] ||
                    (string)$pipe->bandwidthMetric !== 'Kbit') {
                    throw new RuntimeException('Rate assignment failed');
                }
            }
        }
        if (count($model->performValidation(true)) !== 0 || !$model->serializeToConfig(true)) {
            throw new RuntimeException('Validation failed');
        }
        $config->save(['description'=>'AdaptiveSQM: promote reviewed settled operating rates'], true);
        echo json_encode(['status'=>'saved'], JSON_THROW_ON_ERROR), PHP_EOL;
    } finally {
        $config->unlock();
    }
} catch (Throwable $e) {
    fwrite(STDERR, "AdaptiveSQM native rate save refused or uncertain; inspect the configuration.\n");
    exit(1);
}
