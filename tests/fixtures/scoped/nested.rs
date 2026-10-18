pub struct ItemFn;

impl Clone for ItemFn {
    fn clone(&self) -> Self {
        ItemFn
    }
}

mod printing {
    use super::*;

    impl ToTokens for ItemFn {
        fn to_tokens(&self) {
            let _ = 1;
        }
    }

    trait Helper {
        fn help(&self) {}
    }

    fn free() {}

    mod deeper {
        impl Deep for super::ItemFn {
            fn deep(&self) {}
        }
    }
}

mod declared;
