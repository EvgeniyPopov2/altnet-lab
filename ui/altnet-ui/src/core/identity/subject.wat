(module
  ;; One input plane for each channel, padded with zeroes. A tap is a
  ;; (byte offset, weight) pair. Each step computes 16 adjacent positions.
  (memory (export "memory") 544 544)
  (func (export "plane") (param $dst i32) (param $length i32)
    (param $end i32) (param $bias f32)
    (local $i i32) (local $tap i32) (local $p i32) (local $w v128)
    (local $a v128) (local $b v128) (local $c v128) (local $d v128)
    (loop $pixels
      (local.set $tap (i32.const 0))
      (local.set $a (f32x4.splat (local.get $bias)))
      (local.set $b (local.get $a))
      (local.set $c (local.get $a))
      (local.set $d (local.get $a))
      (loop $weights
        (local.set $p (i32.add (local.get $i) (i32.load (local.get $tap))))
        (local.set $w (v128.load32_splat offset=4 (local.get $tap)))
        (local.set $a (f32x4.add (local.get $a) (f32x4.mul (local.get $w) (v128.load (local.get $p)))))
        (local.set $b (f32x4.add (local.get $b) (f32x4.mul (local.get $w) (v128.load offset=16 (local.get $p)))))
        (local.set $c (f32x4.add (local.get $c) (f32x4.mul (local.get $w) (v128.load offset=32 (local.get $p)))))
        (local.set $d (f32x4.add (local.get $d) (f32x4.mul (local.get $w) (v128.load offset=48 (local.get $p)))))
        (br_if $weights (i32.lt_u (local.tee $tap (i32.add (local.get $tap) (i32.const 8))) (local.get $end))))
      (local.set $p (i32.add (local.get $dst) (local.get $i)))
      (v128.store (local.get $p) (local.get $a))
      (v128.store offset=16 (local.get $p) (local.get $b))
      (v128.store offset=32 (local.get $p) (local.get $c))
      (v128.store offset=48 (local.get $p) (local.get $d))
      (br_if $pixels (i32.lt_u (local.tee $i (i32.add (local.get $i) (i32.const 64))) (local.get $length)))))
)
