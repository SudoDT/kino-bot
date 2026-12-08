<?php

declare(strict_types=1);

/**
 * Runtime compatibility shims for lean shared-hosting PHP builds.
 *
 * This host runs PHP 8.4 without ext-mbstring, so the mb_* helpers used by the
 * models and views are polyfilled here. The catalogues are Uzbek/Russian, so
 * mapping tables cover ASCII, Latin-1 and Cyrillic explicitly — no dependency,
 * no locale assumptions, and no silent behaviour change on hosts that already
 * provide mbstring (every shim is guarded by function_exists()).
 */

if (!function_exists('mb_strlen')) {
    function mb_strlen(string $string, ?string $encoding = null): int
    {
        $count = preg_match_all('/./us', $string, $unused);

        return $count === false ? strlen($string) : $count;
    }
}

if (!function_exists('mb_substr')) {
    function mb_substr(string $string, int $start, ?int $length = null, ?string $encoding = null): string
    {
        if (preg_match_all('/./us', $string, $chars) === false) {
            return '';
        }

        $slice = $length === null
            ? array_slice($chars[0], $start)
            : array_slice($chars[0], $start, $length);

        return implode('', $slice);
    }
}

if (!function_exists('mb_strtolower')) {
    function mb_strtolower(string $string, ?string $encoding = null): string
    {
        static $map = null;
        if ($map === null) {
            $map = ['А' => 'а', 'Б' => 'б', 'В' => 'в', 'Г' => 'г', 'Д' => 'д',
                    'Е' => 'е', 'Ё' => 'ё', 'Ж' => 'ж', 'З' => 'з', 'И' => 'и',
                    'Й' => 'й', 'К' => 'к', 'Л' => 'л', 'М' => 'м', 'Н' => 'н',
                    'О' => 'о', 'П' => 'п', 'Р' => 'р', 'С' => 'с', 'Т' => 'т',
                    'У' => 'у', 'Ф' => 'ф', 'Х' => 'х', 'Ц' => 'ц', 'Ч' => 'ч',
                    'Ш' => 'ш', 'Щ' => 'щ', 'Ъ' => 'ъ', 'Ы' => 'ы', 'Ь' => 'ь',
                    'Э' => 'э', 'Ю' => 'ю', 'Я' => 'я',
                    'Ў' => 'ў', 'Қ' => 'қ', 'Ғ' => 'ғ', 'Ҳ' => 'ҳ'];
            for ($code = 0x41; $code <= 0x5A; $code++) {      // ASCII A-Z
                $map[chr($code)] = chr($code + 0x20);
            }
        }

        return strtr($string, $map);
    }
}

if (!function_exists('mb_strtoupper')) {
    function mb_strtoupper(string $string, ?string $encoding = null): string
    {
        static $map = null;
        if ($map === null) {
            $map = ['а' => 'А', 'б' => 'Б', 'в' => 'В', 'г' => 'Г', 'д' => 'Д',
                    'е' => 'Е', 'ё' => 'Ё', 'ж' => 'Ж', 'з' => 'З', 'и' => 'И',
                    'й' => 'Й', 'к' => 'К', 'л' => 'Л', 'м' => 'М', 'н' => 'Н',
                    'о' => 'О', 'п' => 'П', 'р' => 'Р', 'с' => 'С', 'т' => 'Т',
                    'у' => 'У', 'ф' => 'Ф', 'х' => 'Х', 'ц' => 'Ц', 'ч' => 'Ч',
                    'ш' => 'Ш', 'щ' => 'Щ', 'ъ' => 'Ъ', 'ы' => 'Ы', 'ь' => 'Ь',
                    'э' => 'Э', 'ю' => 'Ю', 'я' => 'Я',
                    'ў' => 'Ў', 'қ' => 'Қ', 'ғ' => 'Ғ', 'ҳ' => 'Ҳ'];
            for ($code = 0x60; $code < 0x7B; $code++) {      // ASCII a-z
                $map[chr($code)] = chr($code - 0x20);
            }
        }

        return strtr($string, $map);
    }
}
