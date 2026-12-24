<?php
/**
 * Native OPNsense model adapter. Root CLI only; stage disabled objects.
 * No direct config.xml editing, no configd calls, no service start.
 */
use OPNsense\Core\Config;
use OPNsense\TrafficShaper\TrafficShaper;

function failStage(): never {
    fwrite(STDERR, "AdaptiveSQM native staging refused or failed; inspect the GUI and receipt.\n");
    exit(1);
}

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
    failStage();
}
try {
    $input = stream_get_contents(STDIN, 16385);
    if ($input === false || strlen($input) > 16384) {
        throw new RuntimeException('Invalid request size');
    }
    $spec = json_decode($input, true, 16, JSON_THROW_ON_ERROR);
    if (!is_array($spec) || count($spec) !== 6 || ($spec['schema'] ?? null) !== 1 ||
        !is_string($spec['config_sha256'] ?? null) || !preg_match('/^[0-9a-f]{64}$/D', $spec['config_sha256']) ||
        !is_string($spec['logical_interface'] ?? null) || !preg_match('/^[A-Za-z0-9_]{1,32}$/D', $spec['logical_interface']) ||
        !is_string($spec['runtime_interface'] ?? null) || !preg_match('/^[A-Za-z0-9_]{1,15}$/D', $spec['runtime_interface'])) {
        throw new RuntimeException('Invalid plan');
    }
    foreach (['down_kbit', 'up_kbit'] as $key) {
        if (!is_int($spec[$key] ?? null) || $spec[$key] < 1 || $spec[$key] > 2000000) {
            throw new RuntimeException('Invalid rate');
        }
    }
    require_once '/usr/local/opnsense/mvc/script/load_phalcon.php';
    $schema = simplexml_load_file('/usr/local/opnsense/mvc/app/models/OPNsense/TrafficShaper/TrafficShaper.xml', 'SimpleXMLElement', LIBXML_NONET);
    if ($schema === false || (string)$schema->version !== '1.0.3') {
        throw new RuntimeException('Unsupported native model');
    }
    $config = Config::getInstance();
    $config->lock();
    try {
        if (!hash_equals($spec['config_sha256'], hash_file('sha256', '/conf/config.xml'))) {
            throw new RuntimeException('Configuration changed since preview');
        }
        $model = new TrafficShaper();
        foreach ([$model->pipes->pipe, $model->queues->queue, $model->rules->rule] as $collection) {
            foreach ($collection->iterateItems() as $unused) {
                throw new RuntimeException('Native model is not empty');
            }
        }
        $binding = ['schema' => 1, 'pairs' => []];
        foreach (['down', 'up'] as $i => $direction) {
            $prefix = 'SQM_' . strtoupper($direction);
            $number = $model->newPipeNumber();
            $pipe = $model->pipes->pipe->Add();
            $pipe->setNodes([
                'number' => (string)$number, 'enabled' => '0',
                'bandwidth' => (string)$spec[$direction . '_kbit'], 'bandwidthMetric' => 'Kbit',
                'scheduler' => 'fq_codel', 'mask' => 'none', 'codel_enable' => '0', 'pie_enable' => '0',
                'codel_target' => '5', 'codel_interval' => '100', 'codel_ecn_enable' => '1',
                'fqcodel_limit' => '1024', 'fqcodel_flows' => '1024',
                'description' => $prefix . '_PIPE', 'origin' => 'AdaptiveSQM',
            ]);
            $pipeUuid = (string)$pipe->getAttribute('uuid');

            $number = $model->newQueueNumber();
            $queue = $model->queues->queue->Add();
            $queue->setNodes([
                'number' => (string)$number, 'enabled' => '0', 'pipe' => $pipeUuid,
                'weight' => '100', 'mask' => 'none', 'codel_enable' => '0', 'pie_enable' => '0',
                'description' => $prefix . '_QUEUE', 'origin' => 'AdaptiveSQM',
            ]);
            $queueUuid = (string)$queue->getAttribute('uuid');

            $rule = $model->rules->rule->Add();
            $rule->setNodes([
                'enabled' => '0', 'target' => $queueUuid, 'interface' => $spec['logical_interface'],
                'direction' => $i === 0 ? 'in' : 'out', 'proto' => 'ip',
                'source' => 'any', 'destination' => 'any', 'src_port' => 'any', 'dst_port' => 'any',
                'sequence' => (string)($i + 1), 'description' => $prefix . '_RULE', 'origin' => 'AdaptiveSQM',
            ]);
            $ruleUuid = (string)$rule->getAttribute('uuid');
            if ((string)$pipe->enabled !== '0' || (string)$queue->enabled !== '0' || (string)$rule->enabled !== '0' ||
                (string)$queue->pipe !== $pipeUuid || (string)$rule->target !== $queueUuid ||
                (string)$rule->interface !== $spec['logical_interface']) {
                throw new RuntimeException('Unexpected native field assignment');
            }
            $binding['pairs'][] = [
                'direction' => $direction, 'rule_uuid' => $ruleUuid, 'queue_uuid' => $queueUuid,
                'pipe_uuid' => $pipeUuid, 'logical_interface' => $spec['logical_interface'],
            ];
        }
        if (count($model->performValidation(true)) !== 0 || !$model->serializeToConfig(true)) {
            throw new RuntimeException('Native validation failed');
        }
        // Use native configuration history and save; never bypass validation.
        $config->save(['description' => 'AdaptiveSQM: stage disabled dedicated shaper'], true);
        echo json_encode(['status' => 'staged', 'binding' => $binding], JSON_THROW_ON_ERROR), PHP_EOL;
    } finally {
        $config->unlock();
    }
} catch (Throwable $e) {
    failStage();
}
