<?php

declare(strict_types=1);

namespace KinoBot\Core;

/**
 * Tiny regex router with named segments and per-route method matching.
 */
final class Router
{
    /** @var array<int, array{method: string, pattern: string, keys: array<int,string>, handler: mixed}> */
    private array $routes = [];

    public function get(string $path, mixed $handler): void
    {
        $this->add('GET', $path, $handler);
    }

    public function post(string $path, mixed $handler): void
    {
        $this->add('POST', $path, $handler);
    }

    private function add(string $method, string $path, mixed $handler): void
    {
        $normalised = '/' . trim($path, '/');
        $keys = [];
        $regex = preg_replace_callback(
            '#\{([a-zA-Z_][a-zA-Z0-9_]*)\}#',
            static function (array $m) use (&$keys): string {
                $keys[] = $m[1];
                return '([A-Za-z0-9_\-]+)';
            },
            $normalised
        );

        $this->routes[] = [
            'method' => $method,
            'pattern' => '#^' . $regex . '$#',
            'keys' => $keys,
            'handler' => $handler,
        ];
    }

    public function dispatch(string $method, string $path): void
    {
        $path = '/' . trim($path, '/');
        $pathMatched = false;

        foreach ($this->routes as $route) {
            if (!preg_match($route['pattern'], $path, $matches)) {
                continue;
            }
            $pathMatched = true;
            if ($route['method'] !== strtoupper($method)) {
                continue;
            }

            array_shift($matches);
            $params = [];
            foreach ($route['keys'] as $index => $key) {
                $params[$key] = $matches[$index] ?? '';
            }

            $handler = $route['handler'];
            if (is_array($handler)) {
                [$class, $action] = $handler;
                $instance = new $class();
                $instance->{$action}($params);
                return;
            }
            if (is_callable($handler)) {
                $handler($params);
                return;
            }
        }

        http_response_code($pathMatched ? 405 : 404);
        View::render('error', [
            'title' => $pathMatched ? 'Method Not Allowed' : 'Sahifa topilmadi',
            'code' => $pathMatched ? 405 : 404,
            'message' => $pathMatched
                ? 'Bu so\'rov usuli qo\'llab-quvvatlanmaydi.'
                : 'Siz izlagan sahifa mavjud emas.',
        ], 'layout');
    }
}
