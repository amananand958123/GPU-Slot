package com.gpuslot.exception;

public final class Errors {
    private Errors() {}

    public static class NotFound extends RuntimeException {
        public NotFound(String what) { super(what + " not found"); }
    }

    public static class QuotaExceeded extends RuntimeException {
        public QuotaExceeded(String msg) { super(msg); }
    }
}
