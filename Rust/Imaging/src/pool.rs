//! Work stealing: every worker keeps its own queue and works through it newest first.
//! An idle worker takes the older half of the longest queue (the worker furthest behind).
use std::collections::VecDeque;
use std::panic::{AssertUnwindSafe,catch_unwind};
use std::sync::atomic::{AtomicBool,AtomicUsize,Ordering};
use std::sync::{Mutex,MutexGuard};
use std::time::Duration;

fn lock<T>(queue:&Mutex<VecDeque<T>>)->MutexGuard<'_,VecDeque<T>> {
    queue.lock().unwrap_or_else(|poisoned|poisoned.into_inner())
}

fn steal<T>(queues:&[Mutex<VecDeque<T>>],me:usize)->Option<T> {
    let victim=(0..queues.len()).filter(|&i|i!=me).max_by_key(|&i|lock(&queues[i]).len())?;
    let mut taken:VecDeque<T>={
        let mut theirs=lock(&queues[victim]);
        let half=theirs.len().div_ceil(2);
        theirs.drain(..half).collect()  // the oldest items: the biggest unvisited parts
    };
    let first=taken.pop_front();
    lock(&queues[me]).extend(taken);
    first
}

/// Run `work` on every seed and on every item it pushes, on `workers` threads.
/// `stop` ends the work early; a panic in `work` stops the others and is returned as an error.
pub(crate) fn run<T:Send,F>(workers:usize,seeds:Vec<T>,stop:&AtomicBool,work:F)->Result<(),String>
where F:Fn(T,&mut dyn FnMut(T))+Sync {
    let workers=workers.clamp(1,64);
    let queues:Vec<Mutex<VecDeque<T>>>=(0..workers).map(|_|Mutex::new(VecDeque::new())).collect();
    let pending=AtomicUsize::new(seeds.len());  // queued or running items
    let failed=AtomicBool::new(false);
    for (i,seed) in seeds.into_iter().enumerate() { lock(&queues[i%workers]).push_back(seed); }
    std::thread::scope(|scope| for me in 0..workers {
        let (queues,pending,failed,work)=(&queues,&pending,&failed,&work);
        scope.spawn(move || while !stop.load(Ordering::Relaxed) && pending.load(Ordering::Acquire)>0 {
            let next=lock(&queues[me]).pop_back();
            let Some(item)=next.or_else(||steal(queues,me)) else {
                std::thread::sleep(Duration::from_micros(200));
                continue;
            };
            let mut push=|child:T|{ pending.fetch_add(1,Ordering::AcqRel); lock(&queues[me]).push_back(child); };
            if catch_unwind(AssertUnwindSafe(||work(item,&mut push))).is_err() {
                failed.store(true,Ordering::Relaxed);
                stop.store(true,Ordering::Relaxed);
            }
            pending.fetch_sub(1,Ordering::AcqRel);
        });
    });
    if failed.load(Ordering::Relaxed) { Err("Вътрешна грешка при паралелната работа.".into()) } else { Ok(()) }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;
    use std::sync::Mutex;

    #[test]
    fn every_item_is_done_once_and_work_is_shared() {
        let done=Mutex::new(Vec::new());
        let threads=Mutex::new(HashSet::new());
        // One seed that grows a tree: without stealing a single worker would do it all.
        run(4,vec![0u32],&AtomicBool::new(false),|n,push|{
            if n<4000 { push(2*n+1); push(2*n+2); }
            std::thread::sleep(Duration::from_micros(20));
            done.lock().unwrap().push(n);
            threads.lock().unwrap().insert(std::thread::current().id());
        }).unwrap();
        let mut done=done.into_inner().unwrap();
        done.sort_unstable();
        assert_eq!(done,(0..8001).collect::<Vec<_>>());
        assert!(threads.into_inner().unwrap().len()>1);
    }

    #[test]
    fn stop_and_panic_end_the_work() {
        let stop=AtomicBool::new(false);
        let count=AtomicUsize::new(0);
        run(3,vec![0u64],&stop,|n,push|{ if count.fetch_add(1,Ordering::Relaxed)==50 { stop.store(true,Ordering::Relaxed); } push(n+1); push(n+2); }).unwrap();
        assert!(count.load(Ordering::Relaxed)<1000);
        assert!(run(2,vec![1,2,3],&AtomicBool::new(false),|n:i32,_|assert!(n!=2)).is_err());
    }
}
