<?php
/** Loads the add-on's classes (no Composer on the WHMCS host). */
foreach (['Signature', 'ClientIp', 'Store', 'Api', 'Endpoint', 'CapsuleStore'] as $ffcAdminApiClass) {
    if ($ffcAdminApiClass === 'CapsuleStore' && !class_exists('WHMCS\\Database\\Capsule')) {
        continue; // Only usable inside WHMCS; tests use MemoryStore instead.
    }
    require_once __DIR__ . '/' . $ffcAdminApiClass . '.php';
}
unset($ffcAdminApiClass);
