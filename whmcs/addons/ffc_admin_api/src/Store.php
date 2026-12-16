<?php
/**
 * Storage seam. Api talks only to this interface, so its whole decision logic
 * runs in tests against MemoryStore (tests/whmcs-addon/) with no WHMCS present.
 * Production uses CapsuleStore (WHMCS's documented Capsule database layer).
 */

namespace FfcAdminApi;

interface Store
{
    /** @param list<string> $cols @return array<string,mixed>|null */
    public function find(string $table, int $id, array $cols): ?array;

    /**
     * @param array<string,scalar> $where exact-match filters
     * @param list<string> $cols
     * @return list<array<string,mixed>>
     */
    public function select(string $table, array $where, array $cols, int $limit): array;

    /** @param array<string,scalar> $values */
    public function update(string $table, int $id, array $values): void;

    /** @param array<string,scalar> $values */
    public function insert(string $table, array $values): int;

    public function hasTable(string $table): bool;

    public function hasColumn(string $table, string $column): bool;

    /** Runs $fn inside one database transaction; rethrows after rollback. */
    public function transaction(callable $fn);

    /** Writes a line to the WHMCS Activity Log. */
    public function logActivity(string $message): void;

    /** Records a nonce; returns false if it was already used (replay). */
    public function claimNonce(string $nonce, int $now): bool;

    /** Value of one of this add-on's settings in WHMCS, or null when unset. */
    public function addonSetting(string $name): ?string;

    /** True when the add-on is activated in WHMCS (System Settings > Addon Modules). */
    public function addonActive(): bool;

    public function whmcsVersion(): string;

    /** Encrypts with WHMCS's own encrypt helper (the one its stored settings use). */
    public function encrypt(string $plain): string;

    /** Decrypts with WHMCS's own decrypt helper; returns '' when the value does not decrypt. */
    public function decrypt(string $cipher): string;
}
