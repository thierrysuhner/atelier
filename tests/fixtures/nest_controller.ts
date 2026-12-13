import { Controller, Post, Get } from "@nestjs/common";

@Controller("parcels")
export class ParcelController {
  constructor(private readonly service: ParcelService) {}

  @Post()
  register(body: RegisterDto): Parcel {
    return this.service.add(body);
  }

  @Get(
    ":id",
  )
  find(id: string): Parcel {
    return this.service.find(id);
  }

  plain(): void {
    return;
  }
}
