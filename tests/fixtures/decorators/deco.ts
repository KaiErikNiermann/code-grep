@Component({
  selector: "x",
})
class Comp {
  @Input() name = "";
  @HostListener("click")
  onClick() {}
}
