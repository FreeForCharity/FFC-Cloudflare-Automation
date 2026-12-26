<?php
/** In-memory Store for tests: tables are arrays of rows keyed by id. */

namespace FfcAdminApi\Tests;

use FfcAdminApi\Api;
use FfcAdminApi\Store;

final class MemoryStore implements Store
{
    /** @var array<string,array<int,array<string,mixed>>> */
    public $tables = [];
    /** @var array<string,list<string>> */
    public $columns = [];
    /** @var list<string> */
    public $activity = [];
    /** @var array<string,int> */
    public $nonces = [];
    /** @var array<string,string> */
    public $settings = [];
    public $active = true;
    public $failNextUpdate = false;
    /** When true, encrypt() returns text that does not decrypt back (tests the round-trip check). */
    public $brokenEncrypt = false;

    public function __construct()
    {
        foreach (Api::TARGETS as $t) {
            $this->columns[$t['table']] = array_values(array_unique(array_merge($t['read'], $t['write'])));
            $this->tables[$t['table']] = [];
        }
        $this->columns[Api::AUDIT_TABLE] = Api::auditColumns();
        $this->tables[Api::AUDIT_TABLE] = [];
        $this->columns[Api::NONCE_TABLE] = ['nonce', 'created_at'];
        $this->tables[Api::NONCE_TABLE] = [];
        $this->columns[Api::DEPT_TABLE] = Api::DEPT_COLUMNS;
        $this->tables[Api::DEPT_TABLE] = [];
    }

    public function seed(string $table, array $row): void
    {
        $this->tables[$table][(int) $row['id']] = $row;
    }

    public function find(string $table, int $id, array $cols): ?array
    {
        $r = $this->tables[$table][$id] ?? null;
        return $r === null ? null : $this->pick($r, $cols);
    }

    public function select(string $table, array $where, array $cols, int $limit): array
    {
        $out = [];
        $rows = $this->tables[$table];
        if ($table === Api::AUDIT_TABLE) {
            krsort($rows);
        } else {
            ksort($rows);
        }
        foreach ($rows as $r) {
            foreach ($where as $k => $v) {
                if ((string) ($r[$k] ?? '') !== (string) $v) {
                    continue 2;
                }
            }
            $out[] = $this->pick($r, $cols);
            if (count($out) >= $limit) {
                break;
            }
        }
        return $out;
    }

    public function update(string $table, int $id, array $values): void
    {
        if ($this->failNextUpdate) {
            $this->failNextUpdate = false;
            throw new \RuntimeException('simulated failure');
        }
        foreach ($values as $k => $v) {
            $this->tables[$table][$id][$k] = $v;
        }
    }

    public function insert(string $table, array $values): int
    {
        $id = $this->tables[$table] === [] ? 1 : max(array_keys($this->tables[$table])) + 1;
        $this->tables[$table][$id] = ['id' => $id] + $values;
        return $id;
    }

    public function hasTable(string $table): bool
    {
        return isset($this->tables[$table]);
    }

    public function hasColumn(string $table, string $column): bool
    {
        return in_array($column, $this->columns[$table] ?? [], true);
    }

    public function transaction(callable $fn)
    {
        $snapshot = $this->tables;
        try {
            return $fn();
        } catch (\Throwable $e) {
            $this->tables = $snapshot;
            throw $e;
        }
    }

    public function logActivity(string $message): void
    {
        $this->activity[] = $message;
    }

    public function claimNonce(string $nonce, int $now): bool
    {
        if (isset($this->nonces[$nonce])) {
            return false;
        }
        $this->nonces[$nonce] = $now;
        return true;
    }

    public function addonSetting(string $name): ?string
    {
        return $this->settings[$name] ?? null;
    }

    public function addonActive(): bool
    {
        return $this->active;
    }

    public function whmcsVersion(): string
    {
        return '8.13.1-test';
    }

    /** A stand-in for WHMCS's encrypt(): reversible, and visibly not the plain text. */
    public function encrypt(string $plain): string
    {
        return $this->brokenEncrypt ? 'ENC:broken' : 'ENC:' . base64_encode(strrev($plain));
    }

    public function decrypt(string $cipher): string
    {
        if (strncmp($cipher, 'ENC:', 4) !== 0) {
            return '';
        }
        $raw = base64_decode(substr($cipher, 4), true);
        return $raw === false ? '' : strrev($raw);
    }

    private function pick(array $r, array $cols): array
    {
        $o = [];
        foreach ($cols as $c) {
            $o[$c] = $r[$c] ?? null;
        }
        return $o;
    }
}
