package com.gpuslot;

import org.springframework.boot.SpringApplication;

public class TestGpuslotApplication {

	public static void main(String[] args) {
		SpringApplication.from(GpuslotApplication::main).with(TestcontainersConfiguration.class).run(args);
	}

}
