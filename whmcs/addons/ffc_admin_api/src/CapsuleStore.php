<?php
/**
 * Production Store: WHMCS's Capsule database layer (Illuminate), the same one
 * FFC's hooks in whmcs/hooks/ already use. Loaded only inside WHMCS.
 */

namespace FfcAdminApi;

use WHMCS\Database\Capsule;

final class CapsuleStore implements Store
{
    public const MODULE = 'ffc_admin_api';

    public function find(string $table, int $id, array $cols): ?array
    {
        $row = Capsule::table($table)->where('id', $id)->first($cols);
        return $row === null ? null : (array) $row;
    }

    public function select(string $table, array $where, array $cols, int $limit): array
    {
        $q = Capsule::table($table);
        foreach ($where as $k => $v) {
            $q->where($k, $v);
        }
        $rows = $q->orderBy('id', $table === Api::AUDIT_TABLE ? 'desc' : 'asc')->limit($limit)->get($cols);
        $out = [];
        foreach ($rows as $r) {
            $out[] = (array) $r;
        }
        return $out;
    }

    public function update(string $table, int $id, array $values): void
    {
        if ($table === 'tblcustomfields' && $this->hasColumn($table, 'updated_at')) {
            $values['updated_at'] = gmdate('Y-m-d H:i:s');
        }
        if ($table === 'tblemailtemplates' && $this->hasColumn($table, 'updated_at')) {
            $values['updated_at'] = gmdate('Y-m-d H:i:s');
        }
        $n = Capsule::table($table)->where('id', $id)->update($values);
        if ($n > 1) {
            throw new \RuntimeException('update touched more than one row');
        }
    }

    public function insert(string $table, array $values): int
    {
        return (int) Capsule::table($table)->insertGetId($values);
    }

    public function hasTable(string $table): bool
    {
        return Capsule::schema()->hasTable($table);
    }

    public function hasColumn(string $table, string $column): bool
    {
        return Capsule::schema()->hasColumn($table, $column);
    }

    public function transaction(callable $fn)
    {
        return Capsule::connection()->transaction($fn);
    }

    public function logActivity(string $message): void
    {
        if (function_exists('logActivity')) {
            logActivity($message);
        }
    }

    public function claimNonce(string $nonce, int $now): bool
    {
        Capsule::table(Api::NONCE_TABLE)->where('created_at', '<', gmdate('Y-m-d H:i:s', $now - 86400))->delete();
        try {
            Capsule::table(Api::NONCE_TABLE)->insert(['nonce' => $nonce, 'created_at' => gmdate('Y-m-d H:i:s', $now)]);
            return true;
        } catch (\Throwable $e) {
            // Unique key violation: the nonce was already used.
            return false;
        }
    }

    public function addonSetting(string $name): ?string
    {
        $v = Capsule::table('tbladdonmodules')->where('module', self::MODULE)->where('setting', $name)->value('value');
        return $v === null ? null : (string) $v;
    }

    public function addonActive(): bool
    {
        // WHMCS stores an activated addon's settings (at least 'version' and 'access')
        // in tbladdonmodules and deletes them on deactivation.
        return Capsule::table('tbladdonmodules')->where('module', self::MODULE)->exists();
    }

    public function whmcsVersion(): string
    {
        $v = Capsule::table('tblconfiguration')->where('setting', 'Version')->value('value');
        return $v === null ? 'unknown' : (string) $v;
    }

    public function encrypt(string $plain): string
    {
        if (!function_exists('encrypt')) {
            throw new \RuntimeException('WHMCS encrypt() is not available');
        }
        return (string) \encrypt($plain);
    }

    public function decrypt(string $cipher): string
    {
        if (!function_exists('decrypt')) {
            throw new \RuntimeException('WHMCS decrypt() is not available');
        }
        try {
            $v = @\decrypt($cipher);
        } catch (\Throwable $e) {
            return '';
        }
        return is_string($v) ? $v : '';
    }
}
