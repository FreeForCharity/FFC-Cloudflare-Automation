<?php
/**
 * The FFC admin API's fixed menu of actions.
 *
 * Every write:
 *   - is a dry run unless the request says "dry_run": false;
 *   - names the record's current hash (expected_sha256, from a read) and is refused
 *     if the record changed since that read;
 *   - stores the full before/after values in mod_ffc_admin_api_audit, then writes,
 *     in one transaction, and logs a line to the WHMCS Activity Log;
 *   - can be undone with "revert" from that audit row.
 *
 * There is no delete, no generic query, no pricing column, and "Show on invoice"
 * cannot be switched off on a custom field (Clarke's standing rule, 2026-11-13).
 *
 * Each signing key has its own scope (assertKeyMayRun): "read" reads and previews,
 * "write" edits text and fields, and only "secrets" may change a support department's
 * Microsoft mail sign-in settings. Those secrets are never returned, logged or written
 * to the audit table, and that change is not revertible (rotate instead).
 * Compatible with PHP 8.1 through 8.4.
 */

namespace FfcAdminApi;

final class ApiError extends \RuntimeException
{
    /** @var string */
    public $kind;

    /** @var array<string,mixed> */
    public $extra;

    /** @param array<string,mixed> $extra */
    public function __construct(string $kind, string $message, array $extra = [])
    {
        parent::__construct($message);
        $this->kind = $kind;
        $this->extra = $extra;
    }
}

final class Api
{
    public const VERSION = '1.1.0';

    public const AUDIT_TABLE = 'mod_ffc_admin_api_audit';

    public const NONCE_TABLE = 'mod_ffc_admin_api_nonce';

    /**
     * What each target may read and write. Changing this list is a reviewed PR.
     * 'write' columns are the ONLY columns any action can change.
     */
    public const TARGETS = [
        'template' => [
            'table' => 'tblemailtemplates',
            'read' => ['id', 'type', 'name', 'language', 'subject', 'message', 'disabled', 'plaintext', 'custom'],
            'list' => ['id', 'type', 'name', 'language', 'subject', 'disabled'],
            'write' => ['subject', 'message'],
        ],
        'product' => [
            'table' => 'tblproducts',
            'read' => ['id', 'gid', 'type', 'name', 'description', 'hidden', 'welcomeemail'],
            'list' => ['id', 'gid', 'type', 'name', 'hidden', 'welcomeemail'],
            'write' => ['name', 'description', 'welcomeemail'],
        ],
        'productgroup' => [
            'table' => 'tblproductgroups',
            'read' => ['id', 'name', 'headline', 'tagline', 'hidden'],
            'list' => ['id', 'name', 'hidden'],
            'write' => ['headline', 'tagline'],
        ],
        'customfield' => [
            'table' => 'tblcustomfields',
            'read' => ['id', 'type', 'relid', 'fieldname', 'fieldtype', 'description', 'fieldoptions', 'regexpr',
                'adminonly', 'required', 'showorder', 'showinvoice', 'sortorder'],
            'list' => ['id', 'type', 'relid', 'fieldname', 'fieldtype', 'description', 'fieldoptions', 'regexpr',
                'adminonly', 'required', 'showorder', 'showinvoice', 'sortorder'],
            'write' => ['fieldname', 'description', 'fieldoptions', 'regexpr', 'adminonly', 'required',
                'showorder', 'showinvoice', 'sortorder'],
        ],
    ];

    public const READ_ACTIONS = [
        'selftest', 'template.get', 'template.list', 'product.get', 'product.list',
        'productgroup.get', 'productgroup.list', 'customfield.get', 'customfield.list',
        'audit.get', 'audit.list', 'department.mailauth.get',
    ];

    public const WRITE_ACTIONS = [
        'template.set', 'product.set', 'productgroup.set', 'customfield.set', 'customfield.add', 'revert',
    ];

    /** Writes that carry a secret. Only the "secrets" key may run them, even as a dry run. */
    public const SECRET_ACTIONS = ['department.mailauth.set'];

    /** The only reads the "secrets" key may run besides its own actions. */
    public const SECRETS_KEY_READS = ['selftest', 'department.mailauth.get'];

    public const DEPT_TABLE = 'tblticketdepartments';

    public const DEPT_COLUMNS = ['id', 'name', 'mail_auth_config'];

    /**
     * Key names inside a department's stored mail sign-in settings (mail_auth_config).
     * WHMCS does not document this format, so a write is refused unless the stored
     * settings already hold the client_id and client_secret keys named here. Confirm the
     * names with department.mailauth.get (config_keys) before the first apply.
     */
    public const MAILAUTH_KEYS = [
        'provider' => 'service_provider',
        'client_id' => 'oauth2_client_id',
        'client_secret' => 'oauth2_client_secret',
        'token' => 'oauth2_refresh_token',
    ];

    /** Smarty tags that execute code or read files; WHMCS 9.x removes most of them too. */
    private const FORBIDDEN_TEMPLATE_PATTERNS = [
        '/\{\s*\/?\s*php\b/i',
        '/\{\s*include_php\b/i',
        '/\{\s*fetch\b/i',
        '/\{\s*eval\b/i',
        '/\{\s*include\b/i',
        '/\{\s*insert\b/i',
        '/\$smarty\s*\./i',
        '/smarty_template/i',
        '/\{\s*config_load\b/i',
        '/\{\s*extends\b/i',
    ];

    /** Smarty modifiers (the part after "|") a template may use. Anything else is refused. */
    private const ALLOWED_MODIFIERS = [
        'capitalize', 'cat', 'count', 'count_characters', 'count_words', 'date_format', 'default',
        'escape', 'htmlspecialchars', 'indent', 'lower', 'nl2br', 'number_format', 'rawurlencode',
        'replace', 'spacify', 'string_format', 'strip', 'strip_tags', 'trim', 'truncate', 'ucfirst',
        'ucwords', 'upper', 'urlencode', 'wordwrap',
    ];

    /** Functions a template expression may call, e.g. {if count($items) > 0}. */
    private const ALLOWED_FUNCTIONS = ['count', 'empty', 'in_array', 'is_array', 'isset', 'strlen'];

    /** Smarty block tags and operators a template may use. Other bare words open an unknown tag. */
    private const ALLOWED_TAG_WORDS = [
        'if', 'elseif', 'else', 'foreach', 'foreachelse', 'section', 'sectionelse', 'literal',
        'ldelim', 'rdelim', 'assign', 'capture', 'strip', 'nocache',
    ];

    private const SMARTY_OPERATORS = [
        'and', 'or', 'not', 'xor', 'eq', 'ne', 'neq', 'gt', 'lt', 'gte', 'lte', 'ge', 'le', 'mod',
        'is', 'even', 'odd', 'div', 'by', 'as',
    ];

    private const FIELD_TYPES = ['text', 'link', 'password', 'dropdown', 'tickbox', 'textarea'];

    /** @var Store */
    private $store;

    /** @var callable(): int */
    private $clock;

    public function __construct(Store $store, ?callable $clock = null)
    {
        $this->store = $store;
        $this->clock = $clock ?? static function (): int {
            return time();
        };
    }

    /**
     * @param array<string,mixed> $request decoded JSON body
     * @return array<string,mixed>
     */
    public function handle(array $request, string $keyId): array
    {
        try {
            $action = $request['action'] ?? null;
            if (!is_string($action)) {
                throw new ApiError('bad_request', 'action is required');
            }
            $params = $request['params'] ?? [];
            if (!is_array($params)) {
                throw new ApiError('bad_request', 'params must be an object');
            }
            $isWrite = in_array($action, self::WRITE_ACTIONS, true) || in_array($action, self::SECRET_ACTIONS, true);
            if (!$isWrite && !in_array($action, self::READ_ACTIONS, true)) {
                throw new ApiError('bad_request', 'unknown action', ['allowed' => array_merge(self::READ_ACTIONS, self::WRITE_ACTIONS, self::SECRET_ACTIONS)]);
            }
            $dryRun = !array_key_exists('dry_run', $request) || $request['dry_run'] !== false;
            self::assertKeyMayRun($keyId, $action, $dryRun);
            if ($action !== 'selftest') {
                $problems = $this->schemaProblems();
                if ($problems !== []) {
                    throw new ApiError('schema', 'the WHMCS schema does not match what this add-on edits; refusing', ['problems' => $problems]);
                }
            }
            $runUrl = $this->str($request, 'run_url', 500, true);

            $data = $this->dispatch($action, $params, $dryRun, $runUrl);
            return ['result' => 'success', 'action' => $action, 'data' => $data];
        } catch (ApiError $e) {
            return ['result' => 'error', 'error' => $e->kind, 'message' => $e->getMessage()] + $e->extra;
        }
    }

    /**
     * Each key's scope. The read key may preview a write (dry run) so the ungated plan
     * job can show the diff; only the write key applies text edits; only the secrets key
     * touches sign-in settings, and it can do nothing else.
     */
    public static function assertKeyMayRun(string $keyId, string $action, bool $dryRun): void
    {
        $secret = in_array($action, self::SECRET_ACTIONS, true);
        switch ($keyId) {
            case 'secrets':
                if ($secret || in_array($action, self::SECRETS_KEY_READS, true)) {
                    return;
                }
                throw new ApiError('forbidden', 'the secrets key only runs the sign-in settings actions');
            case 'write':
                if ($secret) {
                    throw new ApiError('forbidden', 'only the secrets key can change sign-in settings');
                }
                return;
            case 'read':
                if ($secret) {
                    throw new ApiError('forbidden', 'only the secrets key can change sign-in settings');
                }
                if (!$dryRun && in_array($action, self::WRITE_ACTIONS, true)) {
                    throw new ApiError('forbidden', 'the read key cannot apply writes');
                }
                return;
        }
        throw new ApiError('forbidden', 'unknown key');
    }

    /** @param array<string,mixed> $p @return array<string,mixed> */
    private function dispatch(string $action, array $p, bool $dryRun, string $runUrl): array
    {
        switch ($action) {
            case 'selftest':
                return $this->selftest();
            case 'template.get':
                return $this->get('template', $this->id($p, 'id'));
            case 'product.get':
                return $this->get('product', $this->id($p, 'id'));
            case 'productgroup.get':
                return $this->get('productgroup', $this->id($p, 'id'));
            case 'customfield.get':
                $id = $this->id($p, 'id');
                $this->assertEditableField($id);
                return $this->get('customfield', $id);
            case 'template.list':
                return $this->listOf('template', []);
            case 'product.list':
                return $this->listOf('product', []);
            case 'productgroup.list':
                return $this->listOf('productgroup', []);
            case 'customfield.list':
                $type = $this->enum($p, 'type', ['product', 'client']);
                $where = ['type' => $type];
                if (array_key_exists('relid', $p)) {
                    $where['relid'] = $this->int($p, 'relid', 0, PHP_INT_MAX);
                }
                return $this->listOf('customfield', $where);
            case 'audit.list':
                $limit = array_key_exists('limit', $p) ? $this->int($p, 'limit', 1, 200) : 50;
                $rows = $this->store->select(self::AUDIT_TABLE, [], ['id', 'created_at', 'action', 'target', 'target_id', 'reverts', 'run_url'], $limit);
                return ['rows' => $rows];
            case 'audit.get':
                $row = $this->store->find(self::AUDIT_TABLE, $this->id($p, 'id'), self::auditColumns());
                if ($row === null) {
                    throw new ApiError('not_found', 'no such audit row');
                }
                return ['row' => $row];
            case 'template.set':
            case 'product.set':
            case 'productgroup.set':
            case 'customfield.set':
                $target = substr($action, 0, -4);
                if ($target === 'customfield') {
                    $this->assertEditableField($this->id($p, 'id'));
                }
                return $this->set($target, $this->id($p, 'id'), $p, $dryRun, $runUrl, $action, null);
            case 'customfield.add':
                return $this->addField($p, $dryRun, $runUrl);
            case 'revert':
                return $this->revert($p, $dryRun, $runUrl);
            case 'department.mailauth.get':
                return $this->getMailAuth($this->id($p, 'id'));
            case 'department.mailauth.set':
                return $this->setMailAuth($p, $dryRun, $runUrl);
        }
        throw new ApiError('bad_request', 'unknown action');
    }

    /** @return array<string,mixed> */
    private function selftest(): array
    {
        return [
            'addon_version' => self::VERSION,
            'whmcs_version' => $this->store->whmcsVersion(),
            'php_version' => PHP_VERSION,
            'read_only' => $this->readOnly(),
            'schema_problems' => $this->schemaProblems(),
            // Kept apart from schema_problems: a gap here blocks only the mail sign-in actions.
            'mailauth_problems' => $this->mailAuthSchemaProblems(),
        ];
    }

    /** @return list<string> */
    public function schemaProblems(): array
    {
        $problems = [];
        foreach (self::TARGETS as $name => $t) {
            if (!$this->store->hasTable($t['table'])) {
                $problems[] = "missing table {$t['table']}";
                continue;
            }
            foreach (array_unique(array_merge($t['read'], $t['write'])) as $col) {
                if (!$this->store->hasColumn($t['table'], $col)) {
                    $problems[] = "missing column {$t['table']}.{$col}";
                }
            }
        }
        foreach ([self::AUDIT_TABLE, self::NONCE_TABLE] as $own) {
            if (!$this->store->hasTable($own)) {
                $problems[] = "missing table {$own} (activate the add-on in WHMCS)";
            }
        }
        return $problems;
    }

    /** Only product and client fields are in scope; support, addon and other field types are refused. */
    private function assertEditableField(int $id): void
    {
        $row = $this->store->find('tblcustomfields', $id, ['id', 'type']);
        if ($row !== null && !in_array($row['type'], ['product', 'client'], true)) {
            throw new ApiError('bad_request', 'only product and client custom fields can be read or edited');
        }
    }

    /** @return array<string,mixed> */
    private function get(string $target, int $id): array
    {
        $t = self::TARGETS[$target];
        $row = $this->store->find($t['table'], $id, $t['read']);
        if ($row === null) {
            throw new ApiError('not_found', "no {$target} with id {$id}");
        }
        return ['record' => $row, 'sha256' => self::recordHash($row, $t['write'])];
    }

    /** @param array<string,scalar> $where @return array<string,mixed> */
    private function listOf(string $target, array $where): array
    {
        $t = self::TARGETS[$target];
        $rows = $this->store->select($t['table'], $where, $t['list'], 5000);
        return ['rows' => $rows, 'count' => count($rows)];
    }

    /**
     * @param array<string,mixed> $p
     * @param array<string,mixed>|null $forced exact values to write (used by revert)
     * @return array<string,mixed>
     */
    private function set(string $target, int $id, array $p, bool $dryRun, string $runUrl, string $action, ?array $forced, ?int $reverts = null): array
    {
        $t = self::TARGETS[$target];
        $row = $this->store->find($t['table'], $id, $t['read']);
        if ($row === null) {
            throw new ApiError('not_found', "no {$target} with id {$id}");
        }
        $current = self::recordHash($row, $t['write']);
        $expected = $p['expected_sha256'] ?? null;
        if (!is_string($expected) || !preg_match('/^[a-f0-9]{64}$/', $expected)) {
            throw new ApiError('bad_request', 'expected_sha256 is required: read the record first and pass its sha256');
        }
        if (!hash_equals($current, $expected)) {
            throw new ApiError('conflict', 'the record changed since it was read; read it again', ['current_sha256' => $current]);
        }

        $values = $forced ?? $this->validatedValues($target, $p, $row);
        $diff = [];
        foreach ($values as $col => $val) {
            if ((string) $row[$col] !== (string) $val) {
                $diff[$col] = ['before' => $row[$col], 'after' => $val];
            }
        }
        if ($diff === []) {
            throw new ApiError('no_change', 'the requested values already match the live record', ['sha256' => $current]);
        }
        $after = $row;
        foreach ($diff as $col => $d) {
            $after[$col] = $d['after'];
        }
        $newHash = self::recordHash($after, $t['write']);
        $result = ['target' => $target, 'id' => $id, 'dry_run' => $dryRun, 'diff' => $diff,
            'sha256_before' => $current, 'sha256_after' => $newHash];
        if ($dryRun) {
            return $result;
        }
        $this->assertWritable();

        $changes = [];
        foreach ($diff as $col => $d) {
            $changes[$col] = $d['after'];
        }
        $before = array_intersect_key($row, array_flip($t['write']));
        $afterW = array_intersect_key($after, array_flip($t['write']));
        $auditId = $this->store->transaction(function () use ($t, $id, $changes, $action, $target, $before, $afterW, $current, $newHash, $runUrl, $reverts) {
            $auditId = $this->store->insert(self::AUDIT_TABLE, [
                'created_at' => gmdate('Y-m-d H:i:s', ($this->clock)()),
                'action' => $action,
                'target' => $target,
                'target_id' => $id,
                'before_json' => self::json($before),
                'after_json' => self::json($afterW),
                'sha256_before' => $current,
                'sha256_after' => $newHash,
                'reverts' => $reverts ?? 0,
                'run_url' => $runUrl,
            ]);
            $this->store->update($t['table'], $id, $changes);
            return $auditId;
        });
        $this->store->logActivity(sprintf('FFC Admin API: %s %s #%d (%s), audit #%d%s',
            $action, $target, $id, implode(', ', array_keys($changes)), $auditId, $runUrl !== '' ? ' ' . $runUrl : ''));
        return $result + ['audit_id' => $auditId];
    }

    /** @param array<string,mixed> $p @return array<string,mixed> */
    private function addField(array $p, bool $dryRun, string $runUrl): array
    {
        $type = $this->enum($p, 'type', ['product', 'client']);
        $relid = $type === 'client' ? 0 : $this->id($p, 'relid');
        if ($type === 'product' && $this->store->find('tblproducts', $relid, ['id']) === null) {
            throw new ApiError('not_found', "no product with id {$relid}");
        }
        $fieldtype = $this->enum($p, 'fieldtype', self::FIELD_TYPES);
        $values = $this->validatedValues('customfield', $p + ['showinvoice' => 'on'], null);
        if (!isset($values['fieldname']) || trim((string) $values['fieldname']) === '') {
            throw new ApiError('bad_request', 'fieldname is required');
        }
        $existing = $this->store->select('tblcustomfields', ['type' => $type, 'relid' => $relid, 'fieldname' => (string) $values['fieldname']], ['id'], 1);
        if ($existing !== []) {
            throw new ApiError('conflict', 'a field with this exact name already exists here', ['existing_id' => $existing[0]['id']]);
        }
        $row = ['type' => $type, 'relid' => $relid, 'fieldtype' => $fieldtype] + [
            'description' => '', 'fieldoptions' => '', 'regexpr' => '', 'adminonly' => '',
            'required' => '', 'showorder' => '', 'showinvoice' => 'on', 'sortorder' => 0,
        ];
        foreach ($values as $col => $val) {
            $row[$col] = $val;
        }
        $result = ['target' => 'customfield', 'dry_run' => $dryRun, 'insert' => $row];
        if ($dryRun) {
            return $result;
        }
        $this->assertWritable();
        $now = gmdate('Y-m-d H:i:s', ($this->clock)());
        $write = self::TARGETS['customfield']['write'];
        [$newId, $auditId] = $this->store->transaction(function () use ($row, $now, $write, $runUrl) {
            $newId = $this->store->insert('tblcustomfields', $row + ['created_at' => $now, 'updated_at' => $now]);
            $afterW = array_intersect_key($row, array_flip($write));
            $auditId = $this->store->insert(self::AUDIT_TABLE, [
                'created_at' => $now, 'action' => 'customfield.add', 'target' => 'customfield',
                'target_id' => $newId, 'before_json' => '', 'after_json' => self::json($afterW),
                'sha256_before' => '', 'sha256_after' => self::recordHash($row, $write), 'reverts' => 0,
                'run_url' => $runUrl,
            ]);
            return [$newId, $auditId];
        });
        $this->store->logActivity(sprintf('FFC Admin API: customfield.add #%d on %s %d, audit #%d%s',
            $newId, $type, $relid, $auditId, $runUrl !== '' ? ' ' . $runUrl : ''));
        return $result + ['id' => $newId, 'audit_id' => $auditId];
    }

    /** @param array<string,mixed> $p @return array<string,mixed> */
    private function revert(array $p, bool $dryRun, string $runUrl): array
    {
        $auditId = $this->id($p, 'audit_id');
        $a = $this->store->find(self::AUDIT_TABLE, $auditId, self::auditColumns());
        if ($a === null) {
            throw new ApiError('not_found', 'no such audit row');
        }
        if ($a['target'] === 'department_mailauth') {
            throw new ApiError('bad_request', 'sign-in settings are never reverted (the audit row holds no secrets); set them again or rotate the secret');
        }
        if ($a['before_json'] === '' || $a['action'] === 'customfield.add') {
            throw new ApiError('bad_request', 'an added field cannot be reverted (this API never deletes); edit it instead');
        }
        $before = json_decode((string) $a['before_json'], true);
        $target = (string) $a['target'];
        if (!is_array($before) || !isset(self::TARGETS[$target])) {
            throw new ApiError('bad_request', 'audit row is not revertible');
        }
        if ($target === 'customfield') {
            $this->assertEditableField((int) $a['target_id']);
        }
        $allowed = array_flip(self::TARGETS[$target]['write']);
        $before = array_intersect_key($before, $allowed);
        return $this->set($target, (int) $a['target_id'], $p, $dryRun, $runUrl, 'revert', $before, $auditId);
    }

    /**
     * Validates the writable columns present in $p for $target.
     * @param array<string,mixed> $p
     * @param array<string,mixed>|null $row current record (null for an insert)
     * @return array<string,scalar>
     */
    private function validatedValues(string $target, array $p, ?array $row): array
    {
        $out = [];
        foreach (self::TARGETS[$target]['write'] as $col) {
            if (!array_key_exists($col, $p)) {
                continue;
            }
            $out[$col] = $this->validateColumn($target, $col, $p);
        }
        if ($out === []) {
            throw new ApiError('bad_request', 'no writable fields given', ['writable' => self::TARGETS[$target]['write']]);
        }
        return $out;
    }

    /** @param array<string,mixed> $p @return scalar */
    private function validateColumn(string $target, string $col, array $p)
    {
        $flags = ['adminonly', 'required', 'showorder', 'showinvoice'];
        if ($target === 'customfield' && in_array($col, $flags, true)) {
            $v = $p[$col];
            if ($v === true || $v === 'on') {
                return 'on';
            }
            if ($v === false || $v === '') {
                if ($col === 'showinvoice') {
                    throw new ApiError('policy', 'Show on invoice stays on for application fields (standing rule); it cannot be turned off here');
                }
                return '';
            }
            throw new ApiError('bad_request', "{$col} must be true or false");
        }
        if ($col === 'sortorder') {
            return $this->int($p, $col, 0, 99999);
        }
        if ($col === 'welcomeemail') {
            $id = $this->int($p, $col, 0, PHP_INT_MAX);
            if ($id !== 0) {
                $tpl = $this->store->find('tblemailtemplates', $id, ['id', 'type']);
                if ($tpl === null || $tpl['type'] !== 'product') {
                    throw new ApiError('bad_request', 'welcomeemail must be 0 or the id of a product email template');
                }
            }
            return $id;
        }
        $limits = [
            'subject' => 255, 'message' => 1048576, 'name' => 255, 'description' => 65535,
            'headline' => 2000, 'tagline' => 2000, 'fieldname' => 255, 'fieldoptions' => 65535, 'regexpr' => 1000,
        ];
        $v = $this->str($p, $col, $limits[$col], $col !== 'name' && $col !== 'fieldname' && $col !== 'subject');
        if ($target === 'template' && ($col === 'message' || $col === 'subject')) {
            foreach (self::FORBIDDEN_TEMPLATE_PATTERNS as $re) {
                if (preg_match($re, $v)) {
                    throw new ApiError('policy', 'template contains a Smarty tag this API refuses to write (code execution or file access)');
                }
            }
            $why = self::smartyProblem($v);
            if ($why !== null) {
                throw new ApiError('policy', "template refused: {$why}");
            }
        }
        if ($col === 'regexpr' && $v !== '' && @preg_match($v, '') === false) {
            throw new ApiError('bad_request', 'regexpr is not a valid regular expression');
        }
        return $v;
    }

    /**
     * Allow-list check of every Smarty tag in a template: tag names, modifiers and
     * function calls must be on the lists above, and object method or static calls are
     * refused. Text inside {literal}...{/literal} and {* comments *} is not code.
     * Returns null when the template is acceptable, otherwise a short reason.
     */
    public static function smartyProblem(string $tpl): ?string
    {
        $tpl = (string) preg_replace('/\{literal\}.*?\{\/literal\}/is', '', $tpl);
        $tpl = (string) preg_replace('/\{\*.*?\*\}/s', '', $tpl);
        // Smarty treats "{" followed by whitespace as plain text (auto_literal), so skip those.
        if (!preg_match_all('/\{(?!\s)([^{}]*)\}/', $tpl, $m)) {
            return null;
        }
        foreach ($m[1] as $tag) {
            if (strpos($tag, '::') !== false) {
                return 'static calls (::) are not allowed in a Smarty tag';
            }
            if (preg_match('/->\s*[A-Za-z_]\w*\s*\(/', $tag)) {
                return 'object method calls are not allowed in a Smarty tag';
            }
            if (preg_match('/\$\w+\s*\(/', $tag)) {
                return 'variable function calls are not allowed in a Smarty tag';
            }
            if (preg_match('/^\/?([A-Za-z_]\w*)/', $tag, $name)) {
                if (!in_array(strtolower($name[1]), self::ALLOWED_TAG_WORDS, true)) {
                    return "unknown Smarty tag {{$name[1]}} (a leftover placeholder?)";
                }
            }
            if (preg_match_all('/(?<!\|)\|(?!\|)\s*@?([A-Za-z_]\w*)/', $tag, $mods)) {
                foreach ($mods[1] as $mod) {
                    if (!in_array(strtolower($mod), self::ALLOWED_MODIFIERS, true)) {
                        return "the Smarty modifier |{$mod} is not on the allow list";
                    }
                }
            }
            if (preg_match_all('/(?<![\w$])([A-Za-z_]\w*)\s*\(/', $tag, $fns)) {
                foreach ($fns[1] as $fn) {
                    $lower = strtolower($fn);
                    if (!in_array($lower, self::ALLOWED_FUNCTIONS, true)
                        && !in_array($lower, self::ALLOWED_TAG_WORDS, true)
                        && !in_array($lower, self::SMARTY_OPERATORS, true)) {
                        return "the function {$fn}() is not allowed in a Smarty tag";
                    }
                }
            }
        }
        return null;
    }

    /** @return list<string> */
    public function mailAuthSchemaProblems(): array
    {
        if (!$this->store->hasTable(self::DEPT_TABLE)) {
            return ['missing table ' . self::DEPT_TABLE];
        }
        $problems = [];
        foreach (self::DEPT_COLUMNS as $col) {
            if (!$this->store->hasColumn(self::DEPT_TABLE, $col)) {
                $problems[] = 'missing column ' . self::DEPT_TABLE . '.' . $col;
            }
        }
        return $problems;
    }

    /**
     * Reads one department's stored sign-in settings. The decoded settings stay inside
     * this class: callers get only what getMailAuth chooses to show.
     *
     * @return array{row:array<string,mixed>,raw:string,format:string,config:array<string,mixed>}
     */
    private function readMailAuth(int $id): array
    {
        $problems = $this->mailAuthSchemaProblems();
        if ($problems !== []) {
            throw new ApiError('schema', 'this WHMCS keeps no department mail sign-in settings where this add-on looks', ['problems' => $problems]);
        }
        $row = $this->store->find(self::DEPT_TABLE, $id, self::DEPT_COLUMNS);
        if ($row === null) {
            throw new ApiError('not_found', "no support department with id {$id}");
        }
        $raw = (string) ($row['mail_auth_config'] ?? '');
        $format = 'unknown';
        $config = [];
        if (trim($raw) === '') {
            $format = 'empty';
        } elseif (self::isJsonObject($raw, $decoded)) {
            $format = 'plain_json';
            $config = $decoded;
        } else {
            $plain = $this->store->decrypt($raw);
            if ($plain !== '' && self::isJsonObject($plain, $decoded)) {
                $format = 'encrypted_json';
                $config = $decoded;
            }
        }
        return ['row' => $row, 'raw' => $raw, 'format' => $format, 'config' => $config];
    }

    /** @param mixed $decoded */
    private static function isJsonObject(string $s, &$decoded): bool
    {
        $decoded = json_decode($s, true);
        return is_array($decoded) && ($decoded === [] || !array_is_list($decoded));
    }

    /** @param array<string,mixed> $config @return list<string> why a write would be refused */
    private static function mailAuthProblems(string $format, array $config): array
    {
        if ($format === 'empty') {
            return ['no mail sign-in settings are stored for this department yet: choose Microsoft for it once in WHMCS, then check again'];
        }
        if ($format === 'unknown') {
            return ['the stored mail sign-in settings are not JSON this add-on can read (plain or WHMCS-encrypted)'];
        }
        $problems = [];
        foreach (['client_id', 'client_secret'] as $k) {
            $name = self::MAILAUTH_KEYS[$k];
            if (!array_key_exists($name, $config)) {
                $problems[] = "the stored settings have no '{$name}' key; compare config_keys with Api::MAILAUTH_KEYS";
            } elseif ($config[$name] !== null && !is_string($config[$name])) {
                $problems[] = "the stored '{$name}' value is not text";
            }
        }
        $provider = $config[self::MAILAUTH_KEYS['provider']] ?? null;
        if (is_string($provider) && $provider !== '' && stripos($provider, 'microsoft') === false) {
            $problems[] = 'this department is not set to Microsoft mail';
        }
        return $problems;
    }

    /** @param mixed $v */
    private static function filled($v): bool
    {
        return is_string($v) && $v !== '';
    }

    /** The last four characters of an id, enough to recognise it in a public log. */
    private static function hint(string $v): string
    {
        return $v === '' ? '' : '...' . substr($v, -4);
    }

    /** @return array<string,mixed> */
    private function getMailAuth(int $id): array
    {
        $m = $this->readMailAuth($id);
        $c = $m['config'];
        $k = self::MAILAUTH_KEYS;
        $keys = array_map('strval', array_keys($c));
        sort($keys);
        $problems = self::mailAuthProblems($m['format'], $c);
        $provider = $c[$k['provider']] ?? null;
        return [
            'department' => ['id' => (int) $m['row']['id'], 'name' => (string) $m['row']['name']],
            'format' => $m['format'],
            'config_keys' => $keys,
            'provider' => is_string($provider) ? $provider : null,
            'client_id_hint' => self::hint(is_string($c[$k['client_id']] ?? null) ? $c[$k['client_id']] : ''),
            'client_secret_set' => self::filled($c[$k['client_secret']] ?? null),
            'token_set' => self::filled($c[$k['token']] ?? null),
            'ready' => $problems === [],
            'problems' => $problems,
            'sha256' => hash('sha256', $m['raw']),
        ];
    }

    /**
     * Sets one department's Microsoft application (client) ID and client secret, and
     * nothing else: every other stored setting, the connection token included, is kept.
     * The secret is never returned, logged or stored in the audit table.
     *
     * @param array<string,mixed> $p
     * @return array<string,mixed>
     */
    private function setMailAuth(array $p, bool $dryRun, string $runUrl): array
    {
        $id = $this->id($p, 'id');
        $clientId = $p['client_id'] ?? null;
        if (!is_string($clientId) || !preg_match('/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i', $clientId)) {
            throw new ApiError('bad_request', 'client_id must be a Microsoft application (client) ID');
        }
        $secret = $p['client_secret'] ?? null;
        if (!is_string($secret) || !preg_match('/^[\x21-\x7E]{16,256}$/', $secret)) {
            // Never echo the value, not even its length.
            throw new ApiError('bad_request', 'client_secret must be 16 to 256 printable characters with no spaces');
        }

        $m = $this->readMailAuth($id);
        $problems = self::mailAuthProblems($m['format'], $m['config']);
        if ($problems !== []) {
            throw new ApiError('schema', 'the stored mail sign-in settings are not in a shape this add-on writes; nothing was changed', ['problems' => $problems]);
        }
        $current = hash('sha256', $m['raw']);
        $expected = $p['expected_sha256'] ?? null;
        if (!is_string($expected) || !preg_match('/^[a-f0-9]{64}$/', $expected)) {
            throw new ApiError('bad_request', 'expected_sha256 is required: run department.mailauth.get first and pass its sha256');
        }
        if (!hash_equals($current, $expected)) {
            throw new ApiError('conflict', 'the settings changed since they were read; read them again', ['current_sha256' => $current]);
        }

        $k = self::MAILAUTH_KEYS;
        $c = $m['config'];
        $oldId = (string) ($c[$k['client_id']] ?? '');
        $oldSecret = (string) ($c[$k['client_secret']] ?? '');
        $idChanged = strtolower($oldId) !== strtolower($clientId);
        $secretChanged = !hash_equals($oldSecret, $secret);
        if (!$idChanged && !$secretChanged) {
            throw new ApiError('no_change', 'the department already has this client ID and secret', ['sha256' => $current]);
        }
        $c[$k['client_id']] = $clientId;
        $c[$k['client_secret']] = $secret;
        $json = json_encode($c, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
        if (!is_string($json)) {
            throw new ApiError('schema', 'the settings could not be encoded; nothing was changed');
        }
        if ($m['format'] === 'encrypted_json') {
            $stored = $this->store->encrypt($json);
            if ($stored === '' || $this->store->decrypt($stored) !== $json) {
                throw new ApiError('schema', 'WHMCS encrypt/decrypt round trip failed; nothing was changed');
            }
        } else {
            $stored = $json;
        }

        $before = ['client_id' => self::hint($oldId), 'client_secret' => $oldSecret === '' ? 'empty' : 'set'];
        $after = ['client_id' => self::hint($clientId), 'client_secret' => $secretChanged ? 'replaced' : 'unchanged'];
        $result = ['target' => 'department_mailauth', 'id' => $id, 'dry_run' => $dryRun, 'format' => $m['format'],
            'changes' => ['client_id' => $idChanged, 'client_secret' => $secretChanged],
            'before' => $before, 'after' => $after, 'sha256_before' => $current];
        if ($dryRun) {
            return $result;
        }
        $this->assertWritable();

        $newHash = hash('sha256', $stored);
        $auditId = $this->store->transaction(function () use ($id, $stored, $before, $after, $current, $newHash, $runUrl) {
            $auditId = $this->store->insert(self::AUDIT_TABLE, [
                'created_at' => gmdate('Y-m-d H:i:s', ($this->clock)()),
                'action' => 'department.mailauth.set',
                'target' => 'department_mailauth',
                'target_id' => $id,
                'before_json' => self::json($before),
                'after_json' => self::json($after),
                'sha256_before' => $current,
                'sha256_after' => $newHash,
                'reverts' => 0,
                'run_url' => $runUrl,
            ]);
            $this->store->update(self::DEPT_TABLE, $id, ['mail_auth_config' => $stored]);
            return $auditId;
        });
        $changed = array_keys(array_filter($result['changes']));
        $this->store->logActivity(sprintf('FFC Admin API: department.mailauth.set department #%d (%s), audit #%d%s',
            $id, implode(', ', $changed), $auditId, $runUrl !== '' ? ' ' . $runUrl : ''));
        return $result + ['sha256_after' => $newHash, 'audit_id' => $auditId,
            'next_step' => 'Sign in with Microsoft once on this department in WHMCS so it stores a fresh connection token.'];
    }

    private function assertWritable(): void
    {
        if ($this->readOnly()) {
            throw new ApiError('read_only', 'the add-on is set to read-only in WHMCS (Addon Modules > FFC Admin API)');
        }
    }

    private function readOnly(): bool
    {
        return $this->store->addonSetting('read_only') === 'on';
    }

    /** @param array<string,mixed> $row @param list<string> $cols */
    public static function recordHash(array $row, array $cols): string
    {
        $subset = [];
        foreach ($cols as $c) {
            $subset[$c] = (string) ($row[$c] ?? '');
        }
        ksort($subset);
        return hash('sha256', self::json($subset));
    }

    /** @param mixed $v */
    public static function json($v): string
    {
        return (string) json_encode($v, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    }

    /** @return list<string> */
    public static function auditColumns(): array
    {
        return ['id', 'created_at', 'action', 'target', 'target_id', 'before_json', 'after_json',
            'sha256_before', 'sha256_after', 'reverts', 'run_url'];
    }

    /** @param array<string,mixed> $p */
    private function id(array $p, string $k): int
    {
        return $this->int($p, $k, 1, PHP_INT_MAX);
    }

    /** @param array<string,mixed> $p */
    private function int(array $p, string $k, int $min, int $max): int
    {
        $v = $p[$k] ?? null;
        if (is_string($v) && preg_match('/^\d+$/', $v)) {
            $v = (int) $v;
        }
        if (!is_int($v) || $v < $min || $v > $max) {
            throw new ApiError('bad_request', "{$k} must be an integer from {$min} to {$max}");
        }
        return $v;
    }

    /** @param array<string,mixed> $p */
    private function str(array $p, string $k, int $max, bool $allowEmpty): string
    {
        if (!array_key_exists($k, $p)) {
            if ($allowEmpty) {
                return '';
            }
            throw new ApiError('bad_request', "{$k} is required");
        }
        $v = $p[$k];
        if (!is_string($v)) {
            throw new ApiError('bad_request', "{$k} must be a string");
        }
        if (!$allowEmpty && trim($v) === '') {
            throw new ApiError('bad_request', "{$k} cannot be empty");
        }
        if (strlen($v) > $max) {
            throw new ApiError('bad_request', "{$k} is longer than {$max} bytes");
        }
        if (preg_match('//u', $v) !== 1) {
            throw new ApiError('bad_request', "{$k} is not valid UTF-8");
        }
        return $v;
    }

    /** @param array<string,mixed> $p @param list<string> $allowed */
    private function enum(array $p, string $k, array $allowed): string
    {
        $v = $p[$k] ?? null;
        if (!is_string($v) || !in_array($v, $allowed, true)) {
            throw new ApiError('bad_request', "{$k} must be one of: " . implode(', ', $allowed));
        }
        return $v;
    }
}
